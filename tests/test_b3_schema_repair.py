"""Synthetic model responses and isolated HTTP only; not the missing Live JSON."""
from copy import deepcopy
import importlib
import json
import re
from types import SimpleNamespace

import pytest

from automation_studio.brain_embodiment_contract import validate_brain_provider_candidate
from automation_studio.project_task_plan import TaskPlanError, _hash, validate_task_plan_draft
from automation_studio.brain_provider_host import BrainProviderHost, BrainProviderRegistry
from test_b1_project_task_plan import draft, save, select
from test_b3_task_plan_proposal import ROOT, arguments, generate, owner, wire_items

REGRESSION_META = {"tiers": ("focused",), "area": "b3_schema_repair", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


@pytest.fixture
def http_wire(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "provider_workers"))
    worker = importlib.import_module("deepseek_brain_provider_worker")
    p, service, home, response_file = owner(tmp_path)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "isolated-b3-schema-key")
    sent = []
    def invoke(args, *, base=None, mutate=lambda c: None):
        request = p.prepare("规划待人工审核的任务定义", base=base)
        turn = p.host._provider_turn_input(p.projection, request)
        semantics = {"summary": "模型候选待人工审核", "confidence": .8, "plan": deepcopy(args)}
        mutate(semantics)
        def http(path, key, timeout, body):
            sent.append(body)
            assert path == "/chat/completions" and key == "isolated-b3-schema-key"
            assert body["response_format"] == {"type": "json_object"} and body["max_tokens"] == 2048
            return {"model": "deepseek-flash", "choices": [{"finish_reason": "stop",
                "message": {"content": json.dumps(semantics)}}]}
        monkeypatch.setattr(worker, "_http", http)
        result = worker.handle({"schema": "brain_provider_worker_request_v0_1", "provider_id": "provider.deepseek.api",
            "model_id": "deepseek-flash", "network_scope": "OFFICIAL_HTTPS", "turn": turn,
            "settings": {"api_base_url": "https://api.deepseek.com"}})
        assert "isolated-b3-schema-key" not in json.dumps(result) + json.dumps(sent)
        return request, result
    invoke.sent = sent
    return p, service, response_file, invoke


@pytest.mark.parametrize("revision", [False, True])
def test_http_create_and_revision_arguments_then_original_host_review_cas(http_wire, revision):
    p, service, response_file, invoke = http_wire
    original = save(service, draft(service)) if revision else None
    if original: select(service, original)
    a = arguments(service)
    if original:
        a.update(goal=original.payload["goal"], items=wire_items(original.payload["items"], "existing"))
    a["items"][1]["title"] = "模型提出的待审步骤"
    request, result = invoke(a, base=original)
    assert result["ok"], result
    parsed = validate_brain_provider_candidate(request, result["candidate"], provider_id="provider.deepseek.api", model_id="deepseek-flash")
    assert parsed.intent.arguments == a
    # Feed identical semantic arguments to the existing isolated subprocess Host.
    # This is not a real cloud request or a fabricated Project save receipt.
    response_file.write_text(json.dumps(parsed.intent.arguments), encoding="utf8")
    proposal = p.generate("recording.b3", "recording.plan")
    assert service.selected().payload == original.payload if original else not service.plans()
    assert proposal.evidence["state"] == "UNREVIEWED"
    rows = proposal.draft["items"]
    assert all(re.fullmatch(r"item_[0-9a-f]{32}", row["item_id"]) for row in rows)
    if original: assert [r["item_id"] for r in rows] == [r["item_id"] for r in original.payload["items"]]
    approved = proposal.draft
    approved["items"][1]["description"] = "用户编辑后批准"
    saved = p.approve(proposal, approved, reviewed_hash=_hash(approved))
    assert saved.payload["revision"] == (2 if revision else 1)
    assert saved.payload["author"] == "USER" and saved.payload["approval"] == "DRAFT"
    assert service.load("task.plan." + saved.payload["plan_id"]).payload == saved.payload


@pytest.mark.parametrize("case,path,rule", [
    ("missing-envelope", "$", "required"),
    ("missing-title", "$.plan.goal", "required"),
    ("wrong-type", "$.plan.items[1].dependencies", "type"),
    ("extra-authority", "$.plan", "additionalProperties"),
    ("bad-enum", "$.plan.items[1].completion.kind", "enum"),
    ("missing-local", "$.plan.items[0]", "required"),
])
def test_invalid_http_json_is_rejected_with_safe_exact_path(http_wire, case, path, rule):
    p, service, _, invoke = http_wire
    a = arguments(service)
    secret = "PRIVATE_MODEL_VALUE_NOT_FOR_DIAGNOSTICS"
    def mutate(c):
        if case == "missing-envelope": c.pop("summary")
        if case == "missing-title": c["plan"]["goal"].pop("title")
        if case == "wrong-type": c["plan"]["items"][1]["dependencies"] = secret
        if case == "extra-authority": c["plan"][secret] = True
        if case == "bad-enum": c["plan"]["items"][1]["completion"]["kind"] = secret
        if case == "missing-local": c["plan"]["items"][0].pop("local_ref")
    _, result = invoke(a, mutate=mutate)
    assert not result["ok"] and result["candidate"] is None
    assert result["error_code"] == "BE2_DEEPSEEK_CANDIDATE_SCHEMA_INVALID"
    details = json.loads(result["detail"])
    assert len(result["detail"]) <= 2000 and secret not in result["detail"]
    assert any(e["json_path"] == path and e["validator"] == rule for e in details["errors"])
    assert details["api_finish_reason"] == "stop" and details["max_tokens"] == 2048
    assert not service.plans()


def test_local_names_resolve_by_identity_not_list_order(tmp_path):
    p, service, _, response = owner(tmp_path)
    a = arguments(service)
    rename = {r["local_ref"]: name for r, name in zip(a["items"], ("阶段", "prepare", "edit", "check"))}
    for row in a["items"]:
        row["local_ref"] = rename[row["local_ref"]]
        row["parent_ref"] = rename[row["parent_ref"]] if row["parent_ref"] else ""
        row["dependencies"] = [rename[r] for r in row["dependencies"]]
    a["items"] = list(reversed(a["items"]))
    response.write_text(json.dumps(a), encoding="utf8")
    proposal = generate(p)
    ids = proposal.evidence["local_ref_bindings"]
    by_id = {r["item_id"]: r for r in proposal.draft["items"]}
    assert by_id[ids["check"]]["parent_id"] == ids["阶段"]
    assert by_id[ids["check"]]["dependencies"] == [ids["edit"]]
    assert by_id[ids["edit"]]["dependencies"] == [ids["prepare"]]
    assert all(re.fullmatch(r"item_[0-9a-f]{32}", value) for value in ids.values())
    assert not service.plans()


@pytest.mark.parametrize("case,reason", [
    ("duplicate", "B3_LOCAL_REFERENCE_DUPLICATE"),
    ("unknown-parent", "B3_LOCAL_REFERENCE_UNKNOWN"),
    ("unknown-dependency", "B3_LOCAL_REFERENCE_UNKNOWN"),
])
def test_local_reference_errors_never_guess_or_publish(tmp_path, case, reason):
    p, service, _, response = owner(tmp_path)
    a = arguments(service)
    if case == "duplicate": a["items"][1]["local_ref"] = a["items"][0]["local_ref"]
    if case == "unknown-parent": a["items"][1]["parent_ref"] = "not_in_candidate"
    if case == "unknown-dependency": a["items"][1]["dependencies"] = ["not_in_candidate"]
    response.write_text(json.dumps(a), encoding="utf8")
    with pytest.raises(TaskPlanError, match=reason): generate(p)
    assert not service.plans()


def test_revision_projection_aliases_keep_original_source_identity(tmp_path):
    p, service, _, response = owner(tmp_path)
    original = save(service, draft(service)); select(service, original)
    a = arguments(service); a.update(goal=original.payload["goal"], items=wire_items(original.payload["items"], "existing"))
    a["items"].append({**deepcopy(a["items"][-1]), "local_ref": "final_check", "title": "新增人工复核",
        "dependencies": [a["items"][-1]["local_ref"]]})
    response.write_text(json.dumps(a), encoding="utf8")
    proposal = generate(p, base=original)
    fact = next(f for f in proposal.evidence["snapshot"]["selected"] if f["source_schema"] == "koyori_task_plan_v1")
    assert fact["source_content_hash"] == original.payload["content_hash"]
    assert fact["payload"]["items"][2]["dependencies"] == ["existing_2"]
    assert all(r["item_id"] not in json.dumps(fact["payload"]) for r in original.payload["items"])
    assert [r["item_id"] for r in proposal.draft["items"][:4]] == [r["item_id"] for r in original.payload["items"]]
    assert proposal.draft["items"][-1]["item_id"] not in {r["item_id"] for r in original.payload["items"]}


def test_formal_saved_definition_still_rejects_local_identifiers(tmp_path):
    p, service, _, _ = owner(tmp_path)
    formal = draft(service)
    formal["items"][0]["item_id"] = "prepare"
    with pytest.raises(TaskPlanError, match="TASK_PLAN_ITEM_ID_INVALID"):
        validate_task_plan_draft(formal)
    assert not service.plans()


def test_schema_detail_survives_existing_host_and_b3_evidence(http_wire, tmp_path):
    p, service, response_file, invoke = http_wire
    _, failed = invoke(arguments(service), mutate=lambda c: c["plan"]["goal"].pop("title"))
    assert not failed["ok"]
    failure = tmp_path / "safe_failure.json"
    failure.write_text(json.dumps(failed), encoding="utf8")
    # Isolated Worker ABI transport, with the exact safe HTTP-adapter failure.
    worker = tmp_path / "failure_worker.py"
    worker.write_text("import json,sys\ne=json.load(sys.stdin)\nr=json.load(open(sys.argv[1],encoding='utf8'))\n"
        "r.update(provider_id=e['provider_id'],model_id=e['model_id'],request_id=e['turn']['request_id'])\n"
        "print(json.dumps(r))\n", encoding="utf8")
    registry = BrainProviderRegistry.from_dict({"schema": "brain_provider_registry_v0_1", "providers": [{
        "provider_id": "recording.failure", "model_id": "recording.schema", "network_scope": "NONE",
        "worker_argv": ["{python}", str(worker), str(failure)]}]})
    health = SimpleNamespace(new_work_admission=lambda **kw: {"schema": "device_health_new_work_admission_v0_1",
        "source": "DeviceHealthBodyService", "workload": kw["workload"], "device": kw.get("device", ""),
        "admitted": True, "reason": "HEALTH_ADMITTED"})
    p.host = BrainProviderHost(registry, device_health_service=health)
    with pytest.raises(TaskPlanError, match=r"\$\.plan\.goal"):
        p.generate("recording.failure", "recording.schema")
    record = json.loads((p.evidence_dir / (p.request.request_id + ".json")).read_bytes())
    assert record["provider_result"]["detail"] == failed["detail"]
    assert record["provider_result"]["error_code"] == "BE2_DEEPSEEK_CANDIDATE_SCHEMA_INVALID"
    assert record["state"] == "REJECTED" and not service.plans()


@pytest.mark.parametrize("revision", [False, True])
def test_b3_actual_model_messages_expose_only_planning_semantics(http_wire, revision):
    p, service, _, invoke = http_wire
    original = save(service, draft(service)) if revision else None
    if original: select(service, original)
    a = arguments(service)
    if original: a.update(goal=original.payload["goal"], items=wire_items(original.payload["items"], "existing"))
    request, result = invoke(a, base=original)
    assert result["ok"], result
    body = invoke.sent[-1]
    context = json.loads(body["messages"][1]["content"])
    assert context["goal"] == request.goal_summary
    assert context["mode"] == ("REVISE" if revision else "CREATE")
    forbidden = {"schema", "request_id", "session_id", "turn_id", "goal_ref", "context_digest", "source_schema",
        "candidate_ref", "subject_ref", "admission_surface", "output_contract", "authority", "content_hash", "plan_id"}
    def check(value):
        if isinstance(value, dict):
            assert not (set(value) & forbidden)
            for child in value.values(): check(child)
        elif isinstance(value, list):
            for child in value: check(child)
    check(context)
    system = body["messages"][0]["content"]
    assert "exactly summary, confidence and plan" in system
    assert "PROPOSE_ACTION" not in system and "REQUEST_REASONING" not in system
    assert "brain_intent_candidate_v0_1" not in system and "brain_provider_candidate_v0_1" not in system
    raw = json.dumps(body["messages"])
    for identity in (request.request_id, request.session_id, request.turn_id, request.context_digest):
        assert identity not in raw
    old_turn = p.host._provider_turn_input(p.projection, request)
    assert len(body["messages"][1]["content"]) < len(json.dumps(old_turn, ensure_ascii=False))
    # The original exact turn identity remains bound in the local ABI.
    assert result["candidate"]["request_id"] == request.request_id
    assert result["candidate"]["context_digest"] == request.context_digest
    assert result["candidate"]["intent"]["arguments"] == a


@pytest.mark.parametrize("field", ["schema", "candidate_ref", "subject_ref", "PRIVATE_UNKNOWN_PROPERTY"])
@pytest.mark.parametrize("where", ["root", "plan"])
def test_compact_model_extra_fields_are_rejected_not_silently_removed(http_wire, field, where):
    _, service, _, invoke = http_wire
    def extra(c):
        (c if where == "root" else c["plan"])[field] = "PRIVATE_VALUE_NOT_FOR_LOGS"
    _, result = invoke(arguments(service), mutate=extra)
    assert not result["ok"] and result["candidate"] is None
    detail = json.loads(result["detail"])
    assert "PRIVATE_VALUE_NOT_FOR_LOGS" not in result["detail"]
    assert "PRIVATE_UNKNOWN_PROPERTY" not in result["detail"]
    row = next(r for r in detail["errors"] if r["validator"] == "additionalProperties")
    assert row["json_path"] == ("$" if where == "root" else "$.plan")
    classes = row["extra_property_categories"]
    if field == "schema": assert classes["known_protocol_fields"] == ["schema"]
    elif field in {"subject_ref", "candidate_ref"}: assert classes["known_identity_fields"] == [field]
    else: assert classes["unknown_property_count"] == 1
    assert not service.plans()


@pytest.mark.parametrize("field", ["schema", "candidate_ref", "subject_ref", "PRIVATE_UNKNOWN_PROPERTY"])
def test_original_intent_schema_still_rejects_the_observed_structural_error(tmp_path, monkeypatch, field):
    monkeypatch.syspath_prepend(str(ROOT / "provider_workers"))
    adapter = importlib.import_module("deepseek_brain_provider_worker")
    shared = importlib.import_module("ollama_brain_provider_worker")
    p, service, _, _ = owner(tmp_path)
    request = p.prepare("离线结构复现，不是缺失的真实模型JSON")
    turn = p.host._provider_turn_input(p.projection, request)
    canonical = {"disposition": "CANDIDATE", "summary": "待审模型计划", "error_code": "", "intent": {
        "intent_kind": "PROPOSE_TASK_PLAN", "summary": "待审计划", "capability_handle": "", "confidence": .8,
        "arguments": arguments(service)}}
    schema = shared._candidate_schema(turn)
    assert adapter._schema_errors(schema, canonical) == []
    canonical["intent"][field] = "PRIVATE_VALUE_NOT_FOR_LOGS"
    errors = adapter._schema_errors(schema, canonical)
    assert errors[0]["json_path"] == "$.intent" and errors[0]["validator"] == "additionalProperties"
    assert "PRIVATE_VALUE_NOT_FOR_LOGS" not in json.dumps(errors)
    assert "PRIVATE_UNKNOWN_PROPERTY" not in json.dumps(errors)


def test_compact_null_is_no_action_and_original_be0_be3_identity_checks_still_apply(http_wire):
    from dataclasses import replace
    from automation_studio.brain_intent_admission_routing import BrainIntentAdmissionRouter, BrainIntentAdmissionScope
    p, service, _, invoke = http_wire
    request, result = invoke(arguments(service), mutate=lambda c: c.update(plan=None))
    assert result["ok"] and result["candidate"]["disposition"] == "NO_ACTION"
    assert result["candidate"]["intent"] is None
    response = validate_brain_provider_candidate(request, result["candidate"], provider_id="provider.deepseek.api", model_id="deepseek-flash")
    assert response.intent is None and not service.plans()
    request, result = invoke(arguments(service))
    response = validate_brain_provider_candidate(request, result["candidate"], provider_id="provider.deepseek.api", model_id="deepseek-flash")
    scope = replace(BrainIntentAdmissionScope.from_request(request), context_digest="sha256:" + "f" * 64)
    assert BrainIntentAdmissionRouter().admit(request, response, current_scope=scope).reason == "BE3_CURRENT_CONTEXT_DIGEST_SUPERSEDED"
    forged = deepcopy(result["candidate"]); forged["request_id"] = "forged.request"
    with pytest.raises(ValueError):
        validate_brain_provider_candidate(request, forged, provider_id="provider.deepseek.api", model_id="deepseek-flash")
