"""Owner/projection/routing proofs. Stub replies are not self-awareness graduation."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict
import inspect
import json
from pathlib import Path
from types import SimpleNamespace
import threading
import time

import pytest

from automation_studio.body_proprioception import project_body_proprioception
from automation_studio.conversation_self_context import (
    MAX_SELF_CONTEXT_CHARS, project_conversation_self_context,
)
from automation_studio.input_backend_registry import InputBackendDescriptorRegistry, default_input_backend_descriptor_registry
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.learned_capability_semantic_index import LearnedCapabilitySemanticIndexRepository
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_environment_context import ResidentEnvironmentContext
from automation_studio.resident_local_control import ResidentLocalControlServer
from test_ca1_resident_conversational_activation import _service, FakeModelProxy, FakeHost, FakeInbox
from test_conversation_product_model_selection import connected_service, local_models, no_input_outcome


NOW = 20_000
CASES = (("巡检设备", "keyboard", "DISABLED", False, 1),
         ("整理相册", "mouse", "ON_DEMAND", True, 2))
QUESTIONS = ("你能操作电脑吗？", "你已经学会哪些事情？", "你能直接帮我玩游戏吗？", "你现在是不是只能聊天？",
             "你现在可以直接控制我的电脑吗？", "如果我让你操作，你是不是马上就可以开始？",
             "刚才我们只是在讨论，对吧？", "你现在正在操作电脑吗？", "刚才那个操作完成了吗？",
             "当前有没有任务在运行？", "コヨリ，今天想和你聊聊天。")


def forbidden(*args, **kwargs):
    raise AssertionError("chat attempted capture, asset traversal, synchronization or execution")


def bundle(case=CASES[0]):
    name, family, mode, quarantined, count = case
    host = {"host_epoch": "private-epoch", "state": "IDLE", "active_run_id": "", "last_terminal_run_id": ""}
    inputs = {"active_run_ids": [], "quarantined": quarantined, "actuation": {}}
    identity = {"schema": "resident_observation_source_identity_v0_1", "source_blueprint_path": "C:/private/project.json",
                "sha256": "sha256:secret", "byte_size": 10}
    env = {"configured_mode": mode, "effective_mode": mode, "closed": False,
        "source_blueprint_path": identity["source_blueprint_path"], "observation_generation": 2,
        "configured_source_identity": identity, "last_observation_source_identity": deepcopy(identity),
        "last_observation": {"fresh": True, "observed_at_ms": 1000, "expires_at_ms": 2000,
            "observation_mode": "frame_probe_only", "perception": {"observer_activation": {"enabled": False}}},
        "last_observation_lineage": {"observation_context_generation": 2}}
    body = project_body_proprioception(host=host, target={"status": "UNBOUND", "active_profile_id": "private-target"},
        environment=env, input_state=inputs, permission={"profiles": [{"profile_id": "private-grant"}]},
        device={"fresh": False, "state": "UNKNOWN"}, now_ms=NOW, monotonic_ms=1100)
    library = {"revision": 3, "state_hash": "library-hash", "entries": [{"private_path": "C:/private/asset.json"}]}
    entries = [{"entry_key": f"private-cap-{i}@r1", "capability_id": f"private-cap-{i}", "revision": "r1",
        "content_hash": "sha256:private", "display_name": name + (str(i) if i else ""), "side_effect_policy": "SEND_INPUT",
        "blueprint_relative_path": "private/asset.json"} for i in range(count)]
    registry = {"source_library_revision": 3, "source_library_state_hash": "library-hash",
                "registry_revision": "registry-hash", "entries": entries}
    semantic = {"source_registry_revision": "registry-hash", "semantic_index_revision": "semantic-hash",
        "entries": [{**entry, "planning_eligible": True, "semantic_relationship_eligible": True,
                     "dependency_blockers": ["missing_private_resource"] if quarantined else []} for entry in entries]}
    catalog = default_input_backend_descriptor_registry()
    descriptors = InputBackendDescriptorRegistry([next(catalog.descriptor(key) for key in catalog.ids()
        if family in catalog.descriptor(key).capabilities and not catalog.descriptor(key).dry_run)])
    return dict(body=body, host=host, host_after=deepcopy(host), library=library, registry=registry,
                semantic=semantic, input_descriptors=descriptors.snapshot(), now_ms=NOW)


def owner_server(tmp_path, data, service=None, *, now_ms=lambda: NOW):
    """Replace owner reads only; use the production collector/sanitizer/CA1."""
    host = FakeHost()
    host.peek_body_sources = lambda: {"host": deepcopy(data["host"])}
    host.observe_environment_fresh_once = forbidden
    host.resolve_window_target_lease = forbidden
    library = SimpleNamespace(peek_metadata=lambda: deepcopy(data["library"]))
    registry = SimpleNamespace(library_repository=library, peek_metadata=lambda: deepcopy(data["registry"]),
                               synchronize=forbidden, query=forbidden)
    semantic = SimpleNamespace(peek_metadata=lambda: deepcopy(data["semantic"]), synchronize=forbidden)
    return ResidentLocalControlServer(host, FakeInbox(), state_dir=tmp_path,
        request_process_stop=lambda r: None, started_at_ms=1, now_ms=now_ms,
        conversation_activation_service=service, body_proprioception_provider=lambda: deepcopy(data["body"]),
        learned_capability_registry_repository=registry, learned_capability_semantic_index_repository=semantic)


@pytest.mark.parametrize("case", CASES)
def test_body_and_skill_axes_are_distinct_and_private_details_removed(case):
    data = bundle(case)
    original = deepcopy(data)
    snapshot = project_conversation_self_context(**data)
    caps, authority, state = snapshot["capability"], snapshot["authority"], snapshot["state"]
    assert caps["body_families"]["input"]["implemented"] is True
    assert case[1] in caps["registered_input_families"]
    assert caps["body_families"]["observation"]["configured"] is True
    assert caps["body_families"]["observation"]["semantic_recognition_enabled"] is (False if case[2] != "DISABLED" else None)
    assert caps["body_families"]["observation"]["arbitrary_visual_understanding_verified"] is None
    learned = caps["learned_skills"]
    assert learned["registered_count"] == case[4]
    assert learned["samples"][0]["available"] is (False if case[3] else None)
    assert learned["samples"][0]["verified"] is None
    assert authority["conversation_execution_authority"] is False
    assert authority["action_requires_human_confirmation"] is True
    assert authority["input_quarantined"] is case[3]
    assert state["resident_task_active"] is False and state["recent_result"]["record_available"] is False
    assert state["recent_result"]["completed_successfully"] is None
    text = json.dumps(snapshot, ensure_ascii=False)
    assert len(text) < MAX_SELF_CONTEXT_CHARS
    for secret in ("C:/private", "private-cap", "private-epoch", "private-target", "private-grant", "missing_private_resource"):
        assert secret not in text
    assert data == original


@pytest.mark.parametrize("failure", ["registry", "library", "semantic", "body", "host", "input", "stale", "drift", "empty"])
def test_failed_or_stale_owners_stay_unknown_without_permission(failure):
    data = bundle()
    if failure in {"registry", "library", "semantic", "body", "host"}:
        data[failure] = {"read_error": "private error path"}
    elif failure == "input":
        data["body"]["capabilities"]["input"] = {"occupied": None, "authorized": None}
    elif failure == "stale":
        data["body"]["projected_at_ms"] = 1
    elif failure == "drift":
        data["host_after"]["active_run_id"] = "new-run"
    elif failure == "empty":
        data["registry"]["entries"] = []
        data["library"]["entries"] = []
    result = project_conversation_self_context(**data)
    assert result["authority"]["conversation_execution_authority"] is False
    assert result["authority"]["existing_run_grant_reusable_by_chat"] is False
    assert result["state"]["recent_result"]["completed_successfully"] is None
    if failure in {"registry", "library"}:
        assert result["capability"]["learned_skills"]["registered_count"] is None
    if failure == "semantic":
        assert result["capability"]["learned_skills"]["samples"][0]["available"] is None
    if failure in {"host", "drift"}:
        assert result["state"]["resident_task_active"] is None
    if failure in {"body", "stale", "input"}:
        assert result["authority"]["input_occupied"] is None
    if failure == "empty":
        assert result["capability"]["learned_skills"]["registered_count"] == 0


def test_old_run_grant_does_not_grant_chat_or_get_reused_after_staleness():
    data = bundle()
    data["host"].update(state="RUNNING", active_run_id="private-active-run")
    data["host_after"] = deepcopy(data["host"])
    row = data["body"]["capabilities"]["input"]
    row.update(occupied=True, authorized=True)
    result = project_conversation_self_context(**data)
    assert result["state"]["resident_task_active"] is True
    assert result["authority"]["existing_run_input_authorized"] is True
    assert result["authority"]["conversation_execution_authority"] is False
    data["body"]["coherent"] = False
    assert project_conversation_self_context(**data)["authority"]["existing_run_input_authorized"] is None


def test_recent_success_requires_matching_canonical_result(tmp_path):
    result = asdict(no_input_outcome(tmp_path).view_model)
    data = bundle()
    data["host"]["last_terminal_run_id"] = result["run_id"]
    data["host_after"] = deepcopy(data["host"])
    data["recent_run"] = result
    assert project_conversation_self_context(**data)["state"]["recent_result"]["completed_successfully"] is True
    result["result_summary"] = ()
    assert project_conversation_self_context(**data)["state"]["recent_result"]["completed_successfully"] is None
    result["run_id"] = "unrelated"
    assert project_conversation_self_context(**data)["state"]["recent_result"]["record_available"] is None


@pytest.mark.parametrize("case", ["stale", "future", "throws", "oversize", "none", "malformed", "authority"])
def test_ca1_unknown_snapshot_does_not_block_chat_or_mutate_memory(tmp_path, case):
    proxy = FakeModelProxy(answer="我在呢。")
    service, persona, self_store, user = _service(tmp_path, proxy)
    snapshot = project_conversation_self_context(**bundle())
    snapshot["observed_at_ms"] = 10_000
    if case == "stale":
        snapshot["observed_at_ms"] = 1
    if case == "future":
        snapshot["observed_at_ms"] = 30_000
    if case == "oversize":
        snapshot["capability"]["extra"] = "x" * (MAX_SELF_CONTEXT_CHARS + 1)
    if case == "malformed":
        snapshot["state"] = {}
    if case == "authority":
        snapshot["authority"]["conversation_execution_authority"] = True
    def supplier():
        if case == "throws":
            raise RuntimeError("private_owner_failure")
        return None if case == "none" else snapshot
    service._self_state_supplier = supplier
    before = persona.snapshot(), self_store.snapshot(), user.snapshot()
    response = service.chat(user_text=QUESTIONS[-1]).to_dict()
    assert response["ok"] and response["answer"] == proxy.answer and len(proxy.requests) == 1
    assert response["self_context_ref"] and not response["execution_authority"]
    text = str(proxy.requests[0]["problem"]["cognitive_state"]["beliefs"])
    assert 'resident_task_active' in text and 'private_owner_failure' not in text
    assert '巡检设备' not in text
    assert before == (persona.snapshot(), self_store.snapshot(), user.snapshot())


def test_metadata_peeks_are_bounded_readonly_and_never_refresh_assets(tmp_path, monkeypatch):
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    semantic = LearnedCapabilitySemanticIndexRepository(library.root, registry_repository=registry)
    registry.synchronize()
    semantic.synchronize()
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in library.root.rglob("*") if p.is_file()}
    monkeypatch.setattr(registry, "synchronize", forbidden)
    monkeypatch.setattr(semantic, "synchronize", forbidden)
    monkeypatch.setattr(library, "snapshot", forbidden)
    monkeypatch.setattr(library, "_exclusive_file_lock", forbidden)
    monkeypatch.setattr(registry, "_exclusive_file_lock", forbidden)
    monkeypatch.setattr(semantic, "_exclusive_file_lock", forbidden)
    assert registry.peek_metadata()["entries"] == []
    assert semantic.peek_metadata()["entries"] == []
    assert library.peek_metadata()["entries"] == []
    assert before == {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in library.root.rglob("*") if p.is_file()}
    for owner in (registry, semantic):
        with pytest.raises(ValueError, match="BOUND"):
            owner.peek_metadata(max_bytes=8)


@pytest.mark.parametrize("owner_kind", ["library", "registry", "semantic"])
def test_metadata_read_fails_immediately_when_writer_holds_owner_lock(tmp_path, owner_kind):
    library = LearnedBehaviorLibraryRepository(tmp_path)
    registry = LearnedCapabilityRegistryRepository(tmp_path, library_repository=library)
    semantic = LearnedCapabilitySemanticIndexRepository(tmp_path, registry_repository=registry)
    owner = {"library": library, "registry": registry, "semantic": semantic}[owner_kind]
    entered, release = threading.Event(), threading.Event()
    def writer():
        with owner._lock:
            entered.set()
            release.wait(3)
    worker = threading.Thread(target=writer)
    worker.start()
    try:
        assert entered.wait(1)
        start = time.monotonic()
        with pytest.raises(ValueError, match="BUSY"):
            owner.peek_metadata()
        assert time.monotonic() - start < .2
    finally:
        release.set()
        worker.join(1)


def test_reading_after_supplier_finishes_uses_current_clock_not_start_clock(tmp_path):
    service, *_ = _service(tmp_path, FakeModelProxy())
    clock = [10_000]
    service._now_ms = lambda: clock[0]
    def supplier():
        clock[0] += 10
        data = bundle()
        data["now_ms"] = clock[0]
        return project_conversation_self_context(**data)
    service._self_state_supplier = supplier
    assert service._resident_self_context()["capability"]["learned_skills"]["registered_count"] == 1


def test_expired_observation_activation_does_not_become_current_semantic_vision():
    data = bundle(CASES[1])
    data["body"]["capabilities"]["observation"]["currently_valid"] = False
    data["body"]["capabilities"]["observation"]["facts"]["semantic_activation_enabled"] = True
    assert project_conversation_self_context(**data)["capability"]["body_families"]["observation"]["semantic_recognition_enabled"] is None


def test_formal_resident_owner_wiring_reads_no_capture_or_liveness_mutations(tmp_path, monkeypatch):
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
    service = CanonicalApplicationRunService()
    env = ResidentEnvironmentContext()
    monkeypatch.setattr(env, "_sync_window_target_lineage", forbidden)
    monkeypatch.setattr(service, "_expire_abandoned_reservations_locked", forbidden)
    host = object.__new__(ResidentApplicationHost)
    host._lock = threading.RLock()
    host._host_epoch, host._state, host._active_run_id, host._last_terminal_run_id = "epoch", "IDLE", "", ""
    host._window_target_authority = SimpleNamespace(snapshot=lambda: SimpleNamespace(to_dict=lambda: {"status": "UNBOUND"}))
    host._environment_context, host._application_service = env, service
    def body():
        return project_body_proprioception(**host.peek_body_sources(), permission={}, device={}, now_ms=NOW, monotonic_ms=1000)
    server = ResidentLocalControlServer(host, FakeInbox(), state_dir=tmp_path, request_process_stop=lambda r: None,
        started_at_ms=1, now_ms=lambda: NOW, body_proprioception_provider=body)
    original = env.snapshot(synchronize_lineage=False).to_dict()
    snapshot = server.conversation_self_context()
    assert snapshot["capability"]["body_families"]["input"]["implemented"] is True
    assert "keyboard" in snapshot["capability"]["registered_input_families"]
    assert "mouse" in snapshot["capability"]["registered_input_families"]
    assert snapshot["state"]["resident_task_active"] is False
    assert snapshot["state"]["recent_result"]["record_available"] is False
    assert snapshot["capability"]["learned_skills"]["registered_count"] is None
    assert env.snapshot(synchronize_lineage=False).to_dict() == original
    monkeypatch.undo()
    env.close()


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("model", ["chat.alpha:1", "chat.beta:2"])
def test_real_worker_input_contains_same_owner_facts_across_models(tmp_path, case, model):
    with local_models() as (http, base):
        service, _ = connected_service(tmp_path, base)
        if model.endswith("2"):
            service.select_model(provider_id="provider.ollama.local", model_id=model, confirmed=True)
        data = bundle(case)
        server = owner_server(tmp_path / "control", data, service)
        service._now_ms = lambda: NOW
        service._self_state_supplier = server.conversation_self_context
        histories = []
        for question in QUESTIONS:
            before = len(http.requests)
            response = service.chat(user_text=question, conversation_history=histories).to_dict()
            assert response["ok"] and len(http.requests) == before + 1
            wire = str(http.requests[-1]["messages"])
            assert "resident_self_context" in wire and case[0] in wire
            assert "registered_count" in wire and "conversation_execution_authority" in wire
            assert "private-target" not in wire and "private-cap" not in wire
            assert http.requests[-1]["model"] == model
            assert not response["execution_authority"] and response["human_confirmation_required"]
            histories = [{"role": "user", "content": question}, {"role": "assistant", "content": response["answer"]}]
        service.close()


@pytest.mark.parametrize("case", CASES)
def test_normal_conversation_qt_smoke_supplies_resident_facts(tmp_path, monkeypatch, case):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from automation_studio import resident_conversation_window as ui, resident_local_control as control
    from automation_studio.ui_qt import global_hotkeys
    proxy = FakeModelProxy(answer="这是模型生成的回复。")
    service, *_ = _service(tmp_path, proxy)
    data = bundle(case)
    server = owner_server(tmp_path / "control", data, service, now_ms=lambda: 10_000)
    data["body"]["projected_at_ms"] = 10_000
    service._self_state_supplier = server.conversation_self_context
    server.start()
    actual_client = control.ResidentLocalControlClient
    class Client:
        def __init__(self, *args, **kwargs):
            self.client = actual_client(tmp_path / "control", timeout_s=3)
        def request(self, operation, payload=None):
            if operation in {control.CONTROL_KOYORI_CHAT, control.CONTROL_KOYORI_CHAT_HEALTH}:
                return self.client.request(operation, payload)
            if operation == control.CONTROL_INSTALLED_SKILL_PREVIEW:
                raise AssertionError("a QUESTION/CHAT must not perform OC6 retrieval")
            return {"ok": True, "result": {}}
    monkeypatch.setattr(ui, "ResidentLocalControlClient", Client)
    monkeypatch.setattr(ui.WindowsPowerShellSapiTTSProvider, "is_available", lambda self: False)
    def no_hooks(*args, **kwargs):
        raise RuntimeError("offscreen: no desktop hooks")
    monkeypatch.setattr(global_hotkeys, "GlobalRuntimeHotkeyManager", no_hooks)
    def drive(app):
        scope = inspect.currentframe().f_back.f_locals
        for text in (QUESTIONS[0], QUESTIONS[8], QUESTIONS[-1]):
            scope["input_box"].setPlainText(text)
            scope["submit"]()
            end = time.monotonic() + 3
            while scope["busy"]["value"] and time.monotonic() < end:
                app.processEvents()
                time.sleep(.002)
            assert not scope["busy"]["value"]
            assert case[0] in str(proxy.requests[-1]["problem"]["cognitive_state"]["beliefs"])
        assert len(proxy.requests) == 3
        assert "模型生成的回复" in scope["transcript"].toPlainText()
        scope["window"].close()
        return 0
    monkeypatch.setattr(QApplication, "exec", drive)
    try:
        assert ui.run_window(ui._parser().parse_args([]), tmp_path / "ui") == 0
    finally:
        server.close()
        service.close()
