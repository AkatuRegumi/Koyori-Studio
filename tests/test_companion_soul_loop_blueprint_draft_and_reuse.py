from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog

from automation_studio.blueprint_live_patch import BlueprintPatchProposalStore
from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, load_blueprint_v2, save_blueprint_v2
from automation_studio.brain_provider_host import BrainProviderHost
from automation_studio.koyori_companion_service import (
    KoyoriCompanionService,
    introspect_companion_tools_and_skills,
)
from automation_studio.koyori_companion_settings import KoyoriCompanionSettings
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.reviewed_learned_capability_admission import ReviewedLearnedCapabilityAdmissionService
from tests.test_v4_418_0_ic5_learned_capability_dependency_portability_closure import (
    _direct_admission, _fixture,
)
from automation_studio.product_run_viewmodel import LIFECYCLE_SUCCEEDED
from automation_studio.project_editing_identity import materialize_project_editing_identity
from automation_studio.ui_qt.koyori_companion_host import KoyoriCompanionHost
from automation_studio.ui_qt.widgets import brain_provider_dialog as bpd
from automation_studio.ui_qt.widgets.authored_skill_review_panel import SEMANTIC_FIELDS
from provider_workers import openai_brain_provider_worker as openai_worker
from tests.test_blueprint_debug_navigation import app


REGRESSION_META = {
    "tiers": ("focused",),
    "area": "companion_soul_loop",
    "serial": True,
    "parallel_safe": False,
    "writes": ("tmp_path",),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def _wait(qt_app, predicate, *, timeout_s: float = 5.0) -> None:
    from time import monotonic, sleep

    deadline = monotonic() + timeout_s
    while monotonic() < deadline:
        qt_app.processEvents()
        if predicate():
            return
        sleep(0.01)
    assert predicate()


def _make_approved_registry(tmp_path: Path):
    blueprint, result = _fixture._gt5_verified_blueprint(tmp_path)
    lib_repo = LearnedBehaviorLibraryRepository(tmp_path / "learned_library")
    admission, review = _direct_admission(blueprint, result, lib_repo)
    ReviewedLearnedCapabilityAdmissionService(library_repository=lib_repo, now_ms=lambda: 2000).admit(
        admission, review_owner=review,
    )
    reg_repo = LearnedCapabilityRegistryRepository(lib_repo.root, library_repository=lib_repo)
    indexed, = reg_repo.synchronize()["entries"]
    return reg_repo, indexed


def test_companion_soul_loop_skill_first_zero_token_skips_llm(tmp_path: Path) -> None:
    registry, indexed = _make_approved_registry(tmp_path)
    proposals = BlueprintPatchProposalStore(tmp_path / "state")

    class FailIfCalledHost:
        def resolve(self, *_args):
            return SimpleNamespace(network_scope="OFFICIAL_HTTPS", supported_sensory_kinds=())

        def invoke(self, *_args, **_kwargs):
            raise AssertionError("LLM must NOT be invoked when an approved 0-Token skill matches")

    service = KoyoriCompanionService(
        KoyoriCompanionSettings(chat_backend="brain_provider", chat_provider_id="openai", chat_model_id="gpt-4.1-mini"),
        base_dir=tmp_path / "companion",
        provider_host=FailIfCalledHost(),
    )
    try:
        result = service.draft_blueprint_proposal(
            indexed["display_name"],
            target_dir=tmp_path / "drafts",
            proposal_store=proposals,
            capability_registry=registry,
            cloud_consent=False,
        )
        assert result.ok
        assert result.mode == "matched_learned_skill"
        assert result.llm_calls == 0
        assert result.matched_entry is not None
        assert result.matched_entry.capability_id == indexed["capability_id"]
        name = indexed["display_name"]
        plan = service.draft_blueprint_proposal(
            f"先{name}，然后{name}", target_dir=tmp_path / "drafts",
            proposal_store=proposals, capability_registry=registry, cloud_consent=False,
        )
        assert plan.ok and plan.mode == "matched_local_plan" and plan.llm_calls == 0
        assert len(plan.local_plan["steps"]) == 2 and not proposals.list_pending()
        assert proposals.count_pending() == 0
    finally:
        service.close()


def test_companion_soul_loop_cloud_consent_enforced_and_openai_text_worker_supported(
    tmp_path: Path, monkeypatch, capsys,
) -> None:
    proposals = BlueprintPatchProposalStore(tmp_path / "state")
    invoked = []

    class CloudHost:
        def resolve(self, *_args):
            return SimpleNamespace(network_scope="OFFICIAL_HTTPS", supported_sensory_kinds=("IMAGE_FRAME",))

        def invoke(self, *_args, **_kwargs):
            invoked.append(True)
            raise AssertionError("should have been blocked before invoke")

    service = KoyoriCompanionService(
        KoyoriCompanionSettings(chat_backend="brain_provider", chat_provider_id="gemini", chat_model_id="gemini-3.5-flash-lite"),
        base_dir=tmp_path / "companion",
        provider_host=CloudHost(),
    )
    try:
        blocked = service.draft_blueprint_proposal(
            "帮我写一个喝水提醒",
            target_dir=tmp_path / "drafts",
            proposal_store=proposals,
            cloud_consent=False,
        )
        assert not blocked.ok and blocked.llm_calls == 0
        assert "BE2_CLOUD_PROJECTION_NOT_AUTHORIZED" in blocked.error
        assert not invoked
    finally:
        service.close()

    # Verify openai_brain_provider_worker accepts text-only companion_blueprint_draft_v1 turns (0 images)
    # while still keeping desktop Computer Use image-required.
    outbound = []
    draft_candidate = {
        "disposition": "CANDIDATE",
        "summary": "已生成喝水提醒蓝图草稿",
        "error_code": "",
        "intent": {
            "intent_kind": "RESPOND",
            "summary": "等待后记录喝水提醒",
            "capability_handle": "",
            "confidence": 0.9,
            "arguments": {
                "blueprint": {
                    "name": "喝水提醒",
                    "description": "等待后提示喝水",
                    "entry_node": "start",
                    "nodes": [
                        {"id": "start", "spec": "core.start"},
                        {"id": "step_log", "spec": "core.log", "params": {"message": "记得喝水"}},
                    ],
                    "edges": [
                        {"id": "e1", "kind": "exec", "src_node": "start", "src_port": "success",
                         "dst_node": "step_log", "dst_port": "exec_in"},
                    ],
                },
            },
        },
    }
    monkeypatch.setenv("GEMINI_API_KEY", "fixture-key")
    monkeypatch.setenv("AUTOMATION_STUDIO_BRAIN_PROVIDER_NETWORK_SCOPE", "OFFICIAL_HTTPS")
    monkeypatch.setattr(
        openai_worker,
        "request_completion",
        lambda _url, payload, **_kw: (
            outbound.append(payload),
            {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(draft_candidate)}}]},
        )[1],
    )
    envelope = {
        "schema": openai_worker.WORKER_REQUEST_SCHEMA,
        "provider_id": "gemini",
        "model_id": "gemini-3.5-flash-lite",
        "network_scope": "OFFICIAL_HTTPS",
        "provider_capabilities": {"supported_sensory_kinds": ["IMAGE_FRAME"]},
        "settings": {"api_base_url": "https://generativelanguage.googleapis.com/v1beta/openai"},
        "turn": {
            "request_id": "req.draft.text",
            "session_id": "sess.draft.text",
            "turn_id": "turn.1",
            "goal_ref": "goal.draft",
            "goal_summary": "帮我写一个喝水提醒",
            "context_digest": "sha256:abc",
            "constraints": ["Return one JSON object"],
            "context": [
                {"source_schema": "companion_blueprint_draft_v1", "payload": {"instruction": "帮我写一个喝水提醒"}},
            ],
            "raw_media_embedded_in_context": False,
            "filesystem_path_exposed": False,
            "sensory_attachment_count": 0,
            "sensory_attachments": [],
        },
    }
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=BytesIO(json.dumps(envelope).encode("utf-8"))))
    openai_worker.main()
    result = json.loads(capsys.readouterr().out)
    assert result["ok"], result
    assert result["candidate"]["intent"]["arguments"]["blueprint"]["name"] == "喝水提醒"
    assert isinstance(outbound[0]["messages"][1]["content"], str)
    assert outbound[0]["max_tokens"] == 4096


def test_companion_soul_loop_self_introspection_bounded_repair_and_pending_proposal(tmp_path: Path) -> None:
    proposals = BlueprintPatchProposalStore(tmp_path / "state")
    seen_payloads = []

    class RepairingHost:
        def resolve(self, *_args):
            return SimpleNamespace(network_scope="OFFICIAL_HTTPS", supported_sensory_kinds=())

        def invoke(self, projection, _request, **kwargs):
            assert kwargs["cloud_consent"] is True
            fact_payload = next(
                row["payload"]
                for row in (item.to_dict() for item in projection.selected)
                if row.get("source_schema") == "companion_blueprint_draft_v1"
            )
            seen_payloads.append(fact_payload)
            if len(seen_payloads) == 1:
                # Attempt 1 intentionally uses a wrong port name to exercise canonical compile + 1-shot repair.
                draft = {
                    "name": "定时喝水提醒",
                    "description": r"D:\Private Data\secret-draft.json, target_hwnd=0xACE0",
                    "entry_node": "start",
                    "nodes": [
                        {"id": "start", "spec": "core.start"},
                        {"id": "wait_1", "spec": "core.wait", "params": {"seconds": 0.2}},
                        {"id": "log_1", "spec": "core.log", "params": {"message": "喝水时间到"}},
                    ],
                    "edges": [
                        {"id": "e1", "kind": "exec", "src_node": "start", "src_port": "wrong_port",
                         "dst_node": "wait_1", "dst_port": "exec_in"},
                        {"id": "e2", "kind": "exec", "src_node": "wait_1", "src_port": "success",
                         "dst_node": "log_1", "dst_port": "exec_in"},
                    ],
                }
            else:
                assert fact_payload.get("compiler_errors_to_fix")
                draft = {
                    "name": "定时喝水提醒",
                    "description": "等待后记录喝水日志",
                    "entry_node": "start",
                    "nodes": [
                        {"id": "start", "spec": "core.start"},
                        {"id": "wait_1", "spec": "core.wait", "params": {"seconds": 0.2}},
                        {"id": "log_1", "spec": "core.log", "params": {"message": "喝水时间到"}},
                    ],
                    "edges": [
                        {"id": "e1", "kind": "exec", "src_node": "start", "src_port": "success",
                         "dst_node": "wait_1", "dst_port": "exec_in"},
                        {"id": "e2", "kind": "exec", "src_node": "wait_1", "src_port": "success",
                         "dst_node": "log_1", "dst_port": "exec_in"},
                    ],
                }
            return SimpleNamespace(
                response=SimpleNamespace(
                    intent=SimpleNamespace(
                        intent_kind="RESPOND",
                        summary="草拟完成",
                        capability_handle="",
                        arguments={"blueprint": draft},
                    ),
                ),
                error_code="",
            )

    service = KoyoriCompanionService(
        KoyoriCompanionSettings(chat_backend="brain_provider", chat_provider_id="provider.deepseek.api",
                                chat_model_id="deepseek-v4-pro"),
        base_dir=tmp_path / "companion",
        provider_host=RepairingHost(),
        task_context_provider=lambda: r"当前项目位于 C:\Users\Secret\demo.blueprint_v2.json hwnd=12345",
    )
    try:
        inventory = introspect_companion_tools_and_skills(task_context=r"路径 C:\Secret\file.json")
        assert any(tool["spec"] == "core.wait" for tool in inventory["tools"])
        assert all(not tool["spec"].startswith("desktop.") for tool in inventory["tools"])
        assert "C:\\Secret" not in str(inventory.get("task_awareness", ""))

        result = service.draft_blueprint_proposal(
            "帮我做一个喝水提醒流程",
            target_dir=tmp_path / "drafts",
            proposal_store=proposals,
            cloud_consent=True,
        )
        assert result.ok, result.error
        assert result.mode == "drafted_proposal"
        assert result.llm_calls == 2
        assert result.repaired is True
        assert result.proposal is not None
        assert "C:\\Users\\Secret" not in json.dumps(seen_payloads, ensure_ascii=False)
        assert "hwnd=12345" not in json.dumps(seen_payloads, ensure_ascii=False)
        assert "previous_draft" in seen_payloads[-1]
        assert "secret-draft" not in str(seen_payloads) and "ACE0" not in str(seen_payloads)

        # Must remain pending and NOT written to disk before human approval.
        target_path = Path(result.proposal["blueprint_path"])
        assert not target_path.exists()
        assert proposals.count_pending() == 1
        assert result.proposal["source"] == "companion_llm"
        assert "等待 0.2 秒" in result.human_summary

        # Explicit human approval atomically writes the validated Blueprint v2.
        proposals.mark_status(result.proposal["proposal_id"], "applied", note="test_approved")
        assert target_path.is_file()
        assert proposals.count_pending() == 0

        saved = load_blueprint_v2(target_path)
        assert saved.settings["real_input"] is False
        assert saved.settings["dry_run"] is True
        assert saved.blueprint_interface is not None
        assert len(saved.project_capability_exports) == 1
        export = saved.project_capability_exports[0]
        assert export.enabled is True
        assert all(field in export.metadata for field in SEMANTIC_FIELDS)
        assert "帮我做一个喝水提醒流程" in export.metadata["intent_signature"]["exact_goal_or_trigger"]
        assert "定时喝水提醒" in export.metadata["intent_signature"]["exact_goal_or_trigger"]
    finally:
        service.close()


def test_companion_soul_loop_qt_panel_approve_run_remember_and_cloud_setup(app, tmp_path: Path, monkeypatch) -> None:
    proposals = BlueprintPatchProposalStore(tmp_path / "state")
    credentials: dict[tuple[str, str], str] = {}
    store = SimpleNamespace(
        read=lambda *identity: credentials.get(identity),
        exists=lambda *identity: identity in credentials,
        save=lambda name, endpoint, key: credentials.__setitem__((name, endpoint), key),
        delete=lambda *identity: credentials.pop(identity, None),
    )
    host_backend = BrainProviderHost.from_registry_file(
        "config/resident_brain_provider_registry.json", credential_store=store,
    )

    draft = {
        "name": "午休提示",
        "description": "记录午休提示",
        "entry_node": "start",
        "nodes": [
            {"id": "start", "spec": "core.start"},
            {"id": "log_step", "spec": "core.log", "params": {"message": "该午休啦"}},
        ],
        "edges": [
            {"id": "e1", "kind": "exec", "src_node": "start", "src_port": "success",
             "dst_node": "log_step", "dst_port": "exec_in"},
        ],
    }
    monkeypatch.setattr(
        host_backend,
        "invoke",
        lambda *_a, **_kw: SimpleNamespace(
            response=SimpleNamespace(
                intent=SimpleNamespace(
                    intent_kind="RESPOND",
                    summary="草稿已就绪",
                    capability_handle="",
                    arguments={"blueprint": draft},
                ),
            ),
            error_code="",
        ),
    )

    submitted_runs: list[tuple[Path, bool, str]] = []
    run_snapshots: dict[str, dict] = {}
    reviewed_runs: list[str] = []
    proposals_refreshed: list[bool] = []

    def fake_submit(*, project_path: Path, approved_real_input: bool):
        run_id = f"run.trial.{len(submitted_runs) + 1}"
        submitted_runs.append((Path(project_path), approved_real_input, run_id))
        return {"accepted": True, "run_id": run_id}

    service = KoyoriCompanionService(
        KoyoriCompanionSettings(chat_backend="local_openai_http", local_chat_model="qwen2.5:7b"),
        base_dir=tmp_path / "companion",
        provider_host=host_backend,
    )
    companion_host = KoyoriCompanionHost(
        service=service,
        capability_submit=fake_submit,
        capability_run_snapshot=lambda *, run_id: run_snapshots[run_id],
        proposal_store=proposals,
        draft_target_dir=lambda: tmp_path / "blueprints",
        open_blueprint_studio=lambda _path: None,
        review_run_for_library=reviewed_runs.append,
        proposals_changed=lambda: proposals_refreshed.append(True),
    )
    companion_host.inbox_timer.stop()
    companion_host.reminder_timer.stop()
    panel = companion_host.panel
    try:
        # 1. Zero-JSON Cloud API Key setup via BrainProviderDialog inside Settings -> 对话模型
        def fake_dialog_exec(self):
            self.provider.setCurrentText("openai")
            self.key.setText("test-credential-only-in-memory")
            self._save()
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(bpd.BrainProviderDialog, "exec", fake_dialog_exec)
        panel.show()
        panel.tabs.setCurrentIndex(2)
        panel.select_settings_section("chat")
        panel.configure_cloud_provider_button.click()
        _wait(app, lambda: not panel.settings_busy and service.settings.chat_backend == "brain_provider")
        assert service.settings.chat_provider_id == "openai"
        assert service.settings.chat_model_id == "gpt-4.1-mini"
        assert "已保存 Windows 凭据" in panel.provider_config_status.text()

        # 2. Chat -> Draft Blueprint enforces cloud consent first, then drafts pending proposal.
        panel.tabs.setCurrentIndex(0)
        assert panel.cloud_consent.isVisible()
        assert panel.cloud_session_consent.isVisible()
        panel.chat_input.setText("提醒我午休")
        panel.draft_blueprint_button.click()
        assert "云端授权" in panel.chat_status.text()
        assert proposals.count_pending() == 0

        panel.cloud_consent.setChecked(True)
        panel.draft_blueprint_button.click()
        _wait(app, lambda: not panel.draft_busy and panel.draft_approve_button.isVisible())
        assert "已草拟标准蓝图提案" in panel.capability_details.text()
        assert proposals.count_pending() == 1
        assert proposals_refreshed

        # 3. Explicit Approve saves Blueprint and reveals controlled trial buttons.
        panel.draft_approve_button.click()
        assert panel._saved_draft_path is not None and panel._saved_draft_path.is_file()
        assert panel.saved_trial_button.isVisible()
        assert not panel.remember_skill_button.isVisible()

        # 4. Run 1 finishes UNVERIFIED -> Remember button MUST remain hidden; repair button visible.
        panel.saved_trial_button.click()
        assert len(submitted_runs) == 1
        run_1 = submitted_runs[0][2]
        run_snapshots[run_1] = {
            "found": True,
            "run": {
                "lifecycle_state": LIFECYCLE_SUCCEEDED,
                "started_at": "2026-12-25T10:00:00Z",
                "receipt_summary": [
                    ("ok", True),
                    ("semantic_verification", {"state": "UNVERIFIED"}),
                    ("terminal_cleanup_receipt", {"cleanup_complete": True, "terminal_input_release_confirmed": True}),
                ],
                "result_summary": [],
            },
        }
        list(companion_host._poll_capability_runs())
        assert not panel.remember_skill_button.isVisible()
        assert panel.repair_draft_button.isVisible()

        # 5. Run 2 finishes VERIFIED + clean release -> Remember button opens official review callback.
        panel.saved_trial_button.click()
        assert len(submitted_runs) == 2
        run_2 = submitted_runs[1][2]
        run_snapshots[run_2] = {
            "found": True,
            "run": {
                "lifecycle_state": LIFECYCLE_SUCCEEDED,
                "started_at": "2026-12-25T10:01:00Z",
                "receipt_summary": [
                    ("ok", True),
                    ("semantic_verification", {"state": "VERIFIED"}),
                    ("terminal_cleanup_receipt", {"cleanup_complete": True, "terminal_input_release_confirmed": True}),
                ],
                "result_summary": [],
            },
        }
        list(companion_host._poll_capability_runs())
        assert panel.remember_skill_button.isVisible()
        panel.remember_skill_button.click()
        assert reviewed_runs == [run_2]
    finally:
        companion_host.close()


def test_companion_session_cloud_consent_token_meter_budget_fuse_and_vision_badge(
    app, tmp_path: Path, monkeypatch, capsys,
) -> None:
    # 1. Verify openai_brain_provider_worker emits exact integer usage in detail JSON.
    monkeypatch.setenv("GEMINI_API_KEY", "fixture-key")
    monkeypatch.setenv("AUTOMATION_STUDIO_BRAIN_PROVIDER_NETWORK_SCOPE", "OFFICIAL_HTTPS")
    candidate = {
        "disposition": "CANDIDATE",
        "summary": "收到",
        "error_code": "",
        "intent": {
            "intent_kind": "RESPOND",
            "summary": "收到啦",
            "capability_handle": "",
            "confidence": 0.9,
            "arguments": {},
        },
    }
    monkeypatch.setattr(
        openai_worker,
        "request_completion",
        lambda _url, _payload, **_kw: {
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(candidate)}}],
            "usage": {"prompt_tokens": 320, "completion_tokens": 80, "total_tokens": 400},
        },
    )
    envelope = {
        "schema": openai_worker.WORKER_REQUEST_SCHEMA,
        "provider_id": "gemini",
        "model_id": "gemini-3.5-flash-lite",
        "network_scope": "OFFICIAL_HTTPS",
        "provider_capabilities": {"supported_sensory_kinds": ["IMAGE_FRAME"]},
        "settings": {"api_base_url": "https://generativelanguage.googleapis.com/v1beta/openai"},
        "turn": {
            "request_id": "req.usage.1",
            "session_id": "sess.usage.1",
            "turn_id": "turn.1",
            "goal_ref": "goal.usage",
            "goal_summary": "你好",
            "context_digest": "sha256:abc",
            "constraints": ["Return one JSON object"],
            "context": [{"source_schema": "companion_chat_context_v1", "payload": {"persona": {}}}],
            "raw_media_embedded_in_context": False,
            "filesystem_path_exposed": False,
            "sensory_attachment_count": 0,
            "sensory_attachments": [],
        },
    }
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=BytesIO(json.dumps(envelope).encode("utf-8"))))
    openai_worker.main()
    worker_out = json.loads(capsys.readouterr().out)
    assert worker_out["ok"], worker_out
    assert json.loads(worker_out["detail"])["usage"] == {
        "prompt_tokens": 320, "completion_tokens": 80, "total_tokens": 400,
    }

    # 2. Verify session-scoped text consent, vision screenshot guard, live token counter, and budget circuit-breaker.
    calls: list[bool] = []

    class UsageHost:
        def resolve(self, *_args):
            return SimpleNamespace(network_scope="OFFICIAL_HTTPS", supported_sensory_kinds=("IMAGE_FRAME",))

        def provider_configuration(self, *_args):
            return {"requires_key": True, "credential_saved": True, "environment_configured": False}

        def invoke(self, *_args, **kwargs):
            calls.append(bool(kwargs.get("cloud_consent")))
            return SimpleNamespace(
                response=SimpleNamespace(
                    intent=SimpleNamespace(
                        intent_kind="RESPOND",
                        summary="[happy] 明白啦。",
                        capability_handle="",
                        arguments={},
                    ),
                ),
                error_code="",
                detail=json.dumps({"http_status": 200, "usage": {
                    "prompt_tokens": 500, "completion_tokens": 100, "total_tokens": 600,
                }}),
            )

    service = KoyoriCompanionService(
        KoyoriCompanionSettings(chat_backend="brain_provider", chat_provider_id="gemini",
                                chat_model_id="gemini-3.5-flash-lite"),
        base_dir=tmp_path / "companion",
        provider_host=UsageHost(),
        visual_fetcher=lambda: {"ok": False, "reason": "unbound"},
        visual_state_dir=tmp_path / "visual",
    )
    service.set_cloud_token_budget(1_000)
    companion_host = KoyoriCompanionHost(service=service)
    companion_host.inbox_timer.stop()
    companion_host.reminder_timer.stop()
    panel = companion_host.panel
    try:
        panel.show()
        assert "眼睛 · 可陪看" in panel.vision_badge.text()
        assert "云端 · gemini-3.5-flash-lite" in panel.llm_badge.text()
        assert not panel.local_chat_profile.isVisible()

        # Enable session text consent -> send 1st turn without ticking single-use checkbox.
        panel.cloud_session_consent.setChecked(True)
        panel.chat_input.setText("第一句")
        panel.chat_button.click()
        _wait(app, lambda: not panel.chat_busy and len(calls) == 1)
        assert service.usage_snapshot().cloud_total_tokens == 600
        assert not service.usage_snapshot().last_estimated
        assert "600 / 1,000 tok" in panel.token_usage_label.text()
        assert panel.cloud_session_consent.isChecked()

        # Screenshot upload STILL requires explicit single-use cloud_consent even when session text consent is active.
        panel.include_bound_window.setChecked(True)
        panel.chat_input.setText("看看屏幕")
        panel.chat_button.click()
        assert "陪看绑定窗口" in panel.chat_status.text()
        assert len(calls) == 1
        panel.include_bound_window.setChecked(False)

        # 2nd text turn pushes total from 600 -> 1,200 (>= 1,000 budget) -> fuse trips & unchecks session consent!
        panel.chat_input.setText("第二句")
        panel.chat_button.click()
        _wait(app, lambda: not panel.chat_busy and len(calls) == 2)
        assert service.usage_snapshot().cloud_total_tokens == 1_200
        assert service.usage_snapshot().budget_exceeded is True
        assert not panel.cloud_session_consent.isChecked()
        assert "已达上限已熔断" in panel.token_usage_label.text()

        # 3rd turn with explicit single-use consent is STILL blocked BEFORE calling cloud API!
        panel.cloud_consent.setChecked(True)
        panel.chat_input.setText("第三句不应发出")
        panel.chat_button.click()
        _wait(app, lambda: not panel.chat_busy and "COMPANION_CLOUD_TOKEN_BUDGET_EXCEEDED" in panel.chat_status.text())
        assert len(calls) == 2

        # Reset button clears counter & fuse cleanly.
        panel.reset_usage_button.click()
        assert service.usage_snapshot().cloud_total_tokens == 0
        assert service.usage_snapshot().budget_exceeded is False
        assert "0 / 1,000 tok" in panel.token_usage_label.text()
    finally:
        companion_host.close()


def test_companion_zero_token_saved_blueprint_and_pending_proposal_reuse_with_llm_naming(
    app, tmp_path: Path,
) -> None:
    proposals = BlueprintPatchProposalStore(tmp_path / "state")
    drafts_dir = tmp_path / "blueprints"
    llm_calls: list[str] = []

    class NamingHost:
        def resolve(self, *_args):
            return SimpleNamespace(network_scope="OFFICIAL_HTTPS", supported_sensory_kinds=())

        def provider_configuration(self, *_args):
            return {"requires_key": True, "credential_saved": True, "environment_configured": False}

        def invoke(self, projection, _request, **_kwargs):
            llm_calls.append(projection.goal_summary)
            draft = {
                "name": "两秒后喝水提醒",
                "file_slug": "drink_water_reminder_2s",
                "triggers": ["喝水提醒", "提醒我喝水"],
                "description": "等待 2 秒后记录喝水日志",
                "entry_node": "start",
                "nodes": [
                    {"id": "start", "spec": "core.start"},
                    {"id": "w1", "spec": "core.wait", "params": {"seconds": 2.0}},
                    {"id": "l1", "spec": "core.log", "params": {"message": "记得喝水"}},
                ],
                "edges": [
                    {"id": "e1", "kind": "exec", "src_node": "start", "src_port": "success",
                     "dst_node": "w1", "dst_port": "exec_in"},
                    {"id": "e2", "kind": "exec", "src_node": "w1", "src_port": "success",
                     "dst_node": "l1", "dst_port": "exec_in"},
                ],
            }
            return SimpleNamespace(
                response=SimpleNamespace(
                    intent=SimpleNamespace(
                        intent_kind="RESPOND",
                        summary="草稿已就绪",
                        capability_handle="",
                        arguments={"blueprint": draft},
                    ),
                ),
                error_code="",
            )

    service = KoyoriCompanionService(
        KoyoriCompanionSettings(chat_backend="brain_provider", chat_provider_id="provider.deepseek.api",
                                chat_model_id="deepseek-flash"),
        base_dir=tmp_path / "companion",
        provider_host=NamingHost(),
    )
    companion_host = KoyoriCompanionHost(
        service=service,
        capability_submit=lambda **_kw: {"accepted": True, "run_id": "run.local.reuse"},
        proposal_store=proposals,
        draft_target_dir=lambda: drafts_dir,
    )
    companion_host.inbox_timer.stop()
    companion_host.reminder_timer.stop()
    panel = companion_host.panel
    try:
        # 1st call: genuinely new task -> LLM runs ONCE and names file cleanly using file_slug.
        r1 = service.draft_blueprint_proposal(
            "两秒后记录一条提醒我喝水的日志。",
            target_dir=drafts_dir,
            proposal_store=proposals,
            cloud_consent=True,
        )
        assert r1.ok and r1.mode == "drafted_proposal" and r1.llm_calls == 1
        assert Path(r1.proposal["blueprint_path"]).name == "drink_water_reminder_2s.blueprint_v2.json"

        # 2nd call while still pending (even without trailing period and WITHOUT cloud_consent!) -> 0-Token Tier 3 reuse!
        r2 = service.draft_blueprint_proposal(
            "两秒后记录一条提醒我喝水的日志",
            target_dir=drafts_dir,
            proposal_store=proposals,
            cloud_consent=False,
        )
        assert r2.ok and r2.mode == "matched_pending_proposal" and r2.llm_calls == 0
        assert r2.proposal["proposal_id"] == r1.proposal["proposal_id"]
        assert len(llm_calls) == 1

        # Approve & save -> now sitting in blueprints/drink_water_reminder_2s.blueprint_v2.json.
        proposals.mark_status(r1.proposal["proposal_id"], "applied", note="approved")
        saved_path = drafts_dir / "drink_water_reminder_2s.blueprint_v2.json"
        assert saved_path.is_file()

        # 3rd call via Qt UI with LLM-generated alias "提醒我喝水" and NO cloud consent -> 0-Token Tier 2 saved blueprint!
        panel.show()
        panel.chat_input.setText("提醒我喝水")
        panel.draft_blueprint_button.click()
        assert len(llm_calls) == 1
        assert "已找到本地现成蓝图" in panel.capability_details.text()
        assert panel.saved_trial_button.isVisible()
        assert not panel.saved_live_button.isVisible()  # Pure logic blueprint hides live physical-input button
        assert panel.draft_force_llm.isVisible()

        # 4th call with explicit force_llm=True creates clean versioned filename _v2.
        r4 = service.draft_blueprint_proposal(
            "两秒后记录一条提醒我喝水的日志。",
            target_dir=drafts_dir,
            proposal_store=proposals,
            cloud_consent=True,
            force_llm=True,
        )
        assert r4.ok and r4.mode == "drafted_proposal" and r4.llm_calls == 1
        assert Path(r4.proposal["blueprint_path"]).name == "drink_water_reminder_2s_v2.blueprint_v2.json"
        assert len(llm_calls) == 2

        # 5th: User retargets the pending proposal to a custom folder before approving, and sets blueprint_draft_dir.
        custom_dir = tmp_path / "my_custom_blueprints"
        custom_target = custom_dir / "custom_water.blueprint_v2.json"
        retargeted = proposals.retarget_pending_new_blueprint(r4.proposal["proposal_id"], custom_target)
        assert Path(retargeted["blueprint_path"]) == custom_target.resolve()
        with pytest.raises(ValueError, match="NEW_BLUEPRINT_REVIEW_TARGET_CHANGED"):
            proposals.mark_status(retargeted["proposal_id"], "applied", reviewed_path=r4.proposal["blueprint_path"])
        assert not custom_target.exists() and proposals.count_pending() == 1
        proposals.mark_status(retargeted["proposal_id"], "applied", note="saved_to_custom",
                              reviewed_path=retargeted["blueprint_path"])
        assert custom_target.is_file()
        assert not (drafts_dir / "drink_water_reminder_2s_v2.blueprint_v2.json").exists()

        # Persisted blueprint_draft_dir routes future drafts to custom_dir while still finding project blueprints.
        panel.blueprint_draft_dir.setText(str(custom_dir))
        panel._apply_settings()
        _wait(app, lambda: not panel.settings_busy and service.settings.blueprint_draft_dir == str(custom_dir))
        assert panel._effective_draft_target_dir() == custom_dir.resolve()
    finally:
        companion_host.close()


def test_deepseek_worker_blueprint_draft_flat_schema_and_usage(monkeypatch) -> None:
    from importlib import import_module

    monkeypatch.syspath_prepend(str(Path("provider_workers").resolve()))
    deepseek = import_module("deepseek_brain_provider_worker")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fixture-deepseek-key")
    captured_payload = {}

    def fake_http(_path, _key, _timeout, body):
        captured_payload.update(body)
        return {
            "model": "deepseek-flash",
            "usage": {"prompt_tokens": 920, "completion_tokens": 180, "total_tokens": 1100},
            "choices": [{
                "finish_reason": "stop",
                "message": {
                    "content": json.dumps({
                        "summary": "两秒后输出喝水提醒日志",
                        "blueprint": {
                            "name": "两秒后喝水提醒",
                            "file_slug": "drink_water_reminder_2s",
                            "triggers": ["喝水提醒", "提醒我喝水"],
                            "description": "等待2秒后写日志",
                            "entry_node": "start",
                            "nodes": [
                                {"id": "start", "spec": "core.start", "position": {"x": 0, "y": 0}},
                                {"id": "w1", "spec": "core.wait", "params": {"seconds": 2}, "enabled": True},
                                {"id": "l1", "spec": "core.log", "params": {"message": "记得喝水"}},
                            ],
                            "edges": [
                                {"id": "e1", "kind": "exec", "src_node": "start", "src_port": "success",
                                 "dst_node": "w1", "dst_port": "exec_in"},
                                {"id": "e2", "kind": "exec", "src_node": "w1", "src_port": "success",
                                 "dst_node": "l1", "dst_port": "exec_in"},
                            ],
                        },
                    }, ensure_ascii=False),
                },
            }],
        }

    monkeypatch.setattr(deepseek, "_http", fake_http)
    envelope = {
        "schema": "brain_provider_worker_request_v0_1",
        "provider_id": "provider.deepseek.api",
        "model_id": "deepseek-flash",
        "network_scope": "OFFICIAL_HTTPS",
        "settings": {"api_base_url": "https://api.deepseek.com", "http_timeout_ms": 60000},
        "turn": {
            "request_id": "req.ds.draft.1",
            "session_id": "sess.ds.draft.1",
            "turn_id": "turn.1",
            "goal_ref": "goal.ds.draft",
            "goal_summary": "两秒后记录一条提醒我喝水的日志",
            "context_digest": "sha256:abc",
            "constraints": ["Return one JSON object"],
            "context": [
                {"source_schema": "companion_blueprint_draft_v1", "payload": {"instruction": "两秒后记录一条提醒我喝水的日志"}},
            ],
            "sensory_attachment_count": 0,
            "sensory_attachments": [],
        },
    }
    res = deepseek.handle(envelope)
    assert res["ok"], res
    assert res["candidate"]["disposition"] == "CANDIDATE"
    assert res["candidate"]["intent"]["intent_kind"] == "RESPOND"
    bp = res["candidate"]["intent"]["arguments"]["blueprint"]
    assert bp["file_slug"] == "drink_water_reminder_2s"
    assert bp["triggers"] == ["喝水提醒", "提醒我喝水"]
    assert json.loads(res["detail"])["usage"]["total_tokens"] == 1100
    assert captured_payload["max_tokens"] == 4096

    def invalid_completion(*_args, **_kwargs):
        return {"model": "deepseek-flash", "usage": {"total_tokens": 1500, "secret": "ignored"},
                "choices": [{"finish_reason": "stop", "message": {"content": "not JSON"}}]}

    monkeypatch.setattr(deepseek, "_http", invalid_completion)
    rejected = deepseek.handle(envelope)
    assert not rejected["ok"]
    assert json.loads(rejected["detail"])["usage"] == {"total_tokens": 1500}


def test_cloud_invalid_paid_reply_trips_budget_and_new_service_has_no_consent(tmp_path):
    projections = []

    class PaidFailure:
        def resolve(self, *_):
            return SimpleNamespace(network_scope="OFFICIAL_HTTPS", supported_sensory_kinds=())

        def invoke(self, projected, *_args, **_kwargs):
            projections.append(projected)
            return SimpleNamespace(response=None, error_code="BE2_OPENAI_CANDIDATE_REJECTED",
                                   detail=json.dumps({"usage": {"prompt_tokens": 1100, "completion_tokens": 30}}))

    settings = KoyoriCompanionSettings(chat_backend="brain_provider", chat_provider_id="openai", chat_model_id="model")
    options = {"target_dir": tmp_path / "drafts", "proposal_store": BlueprintPatchProposalStore(tmp_path / "queue")}
    service = KoyoriCompanionService(settings, base_dir=tmp_path / "notes", provider_host=PaidFailure())
    try:
        service.set_cloud_token_budget(1000)
        first = service.draft_blueprint_proposal("编写休息提醒", **options, cloud_consent=True)
        assert not first.ok and first.llm_calls == 1
        assert service.usage_snapshot().cloud_total_tokens == 1130
        blocked = service.draft_blueprint_proposal("编写休息提醒", **options, cloud_consent=True)
        assert not blocked.ok and blocked.llm_calls == 0 and "BUDGET_EXCEEDED" in blocked.error
    finally:
        service.close()
    other = KoyoriCompanionService(settings, base_dir=tmp_path / "notes", provider_host=PaidFailure())
    try:
        assert other.usage_snapshot().cloud_calls == 0
        result = other.draft_blueprint_proposal("编写休息提醒", **options)
        assert not result.ok and "NOT_AUTHORIZED" in result.error
        assert len(projections) == 1 and not options["proposal_store"].count_pending()
    finally:
        other.close()


def test_cloud_chat_scrubs_paths_and_handles_even_in_history(tmp_path):
    projections = []

    class Host:
        def resolve(self, *_):
            return SimpleNamespace(network_scope="OFFICIAL_HTTPS", supported_sensory_kinds=())

        def invoke(self, projected, request, **_kwargs):
            projections.append(str((projected, request)))
            intent = SimpleNamespace(intent_kind="RESPOND", summary="继续。", capability_handle="")
            return SimpleNamespace(response=SimpleNamespace(intent=intent), detail="", error_code="")

    service = KoyoriCompanionService(
        KoyoriCompanionSettings(chat_backend="brain_provider", chat_provider_id="openai", chat_model_id="model"),
        base_dir=tmp_path / "notes", provider_host=Host(),
        task_context_provider=lambda: r"状态 D:\Test Folder\hidden-directory\recent.json，target_hwnd=0xFFAABB",
    )
    try:
        fake_api_key = "sk-proj-" + "AbCdEf1234567890XyZ987654"
        fake_bearer = "Bearer " + "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
        response = service.chat(
            rf"看看 \\server\share\hidden-chat-folder 和 {fake_api_key} 与 Authorization: {fake_bearer} 的记录",
            cloud_consent=True,
            recent_run_summary={"hwnd": 8421005, "asset": "/home/private/hidden-file.png"},
        )
        assert response.ok, response
        assert service.chat("刚才为什么停下？", cloud_consent=True).ok
        assert len(projections) == 2
        assert "companion.chat.history" in projections[1]
        assert not any(
            value in str(projections)
            for value in (
                "8421005",
                "FFAABB",
                "hidden-directory",
                "hidden-file",
                "hidden-chat-folder",
                fake_api_key[:14],
                fake_bearer[7:24],
            )
        )
    finally:
        service.close()
