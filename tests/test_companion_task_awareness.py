import gzip
import json
from types import SimpleNamespace

import pytest

from automation_studio import koyori_companion_service as companion_module
from automation_studio.blueprint_live_patch import BlueprintPatchProposalStore, preview_new_blueprint
from automation_studio.companion_task_awareness import MAX_TASK_CONTEXT_CHARS, read_companion_task_context
from automation_studio.koyori_companion_settings import KoyoriCompanionSettings, publish_companion_event
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.learned_behavior_library import LEARNED_BEHAVIOR_LIBRARY_ROOT_ENV, LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.product_run_viewmodel import freeze_value
from automation_studio.reviewed_learned_capability_admission import ReviewedLearnedCapabilityAdmissionService
from automation_studio.run_reports import summarize_canonical_run_record
from automation_studio.run_storage_settings import RUN_OUTPUT_DIR_ENV
from automation_studio.runtime_plan.recognition_flight_recorder import RecognitionFlightRecorder
from automation_studio.ui_qt.koyori_companion_host import KoyoriCompanionHost
from tests.test_blueprint_debug_navigation import app
from tests.test_home_blueprint_review_and_capability_library_ui import _blueprint, drive_home
from tests.test_koyori_companion_ui_qt import _wait
from tests.test_v4_418_0_ic5_learned_capability_dependency_portability_closure import _direct_admission, _fixture


def _terminal(run_id, *, name="补给日常", verdict="partial", health=False, release=True, real_input=True):
    failed = verdict == "partial"
    stages = [{"stage_id": "restock", "round_index": 3 if failed else 2, "label": "领取补给",
               "execution_state": "failed" if failed else "completed", "effect_state": "UNKNOWN" if failed else "VERIFIED",
               "detail": r"source C:\private\details.png"}]
    if failed:
        stages.append({"stage_id": "later", "label": "尚未进入的阶段", "round_index": 3,
                       "execution_state": "not_started", "effect_state": "UNVERIFIED", "detail": "未执行"})
    receipt = {
        "run_id": run_id, "project_name": name, "source_blueprint_path": r"C:\private\blueprints\supply.blueprint_v2.json",
        "run_state": "failed" if failed else "completed",
        "semantic_verification": {"state": "UNKNOWN" if failed else "VERIFIED"},
        "execution_settings": {"real_input": real_input, "dry_run": not real_input},
        "terminal_cleanup_receipt": {"cleanup_complete": release, "terminal_input_release_confirmed": release},
        "task_progress": {"verified_rounds": 2, "target_rounds": 3 if failed else 2, "completed_rounds": 2,
                          "overall_verdict": verdict, "stages": stages},
        "failure_provenance": {"node_id": "find_supply", "node_error_code": "TARGET_NOT_FOUND",
                               "node_detail": r"private \\share\secret\raw.png"} if failed else {},
    }
    result = {
        "run_id": run_id, "run_elapsed_ms": 2000, "run_finished_at": "2026-12-12T12:02:00+00:00",
        "recognition_health": {
            "node_stats": {"pick_supply": {"min_score": .72, "near_miss_count": 1}},
            "anomalies": [{"kind": "near_miss", "node_id": "pick_supply",
                           "detail": r"C:\private\shots.png", "snapshot": "RAW_PIXELS_NOT_CONTEXT"}],
        } if health else {},
    }
    return receipt, result


def _archive(output, receipt, result):
    directory = output / "canonical_runs" / receipt["run_id"]
    directory.mkdir(parents=True)
    path = directory / "canonical_run_evidence.json.gz"
    with gzip.open(path, "wt", encoding="utf-8") as stream:
        json.dump({"schema": "canonical_run_evidence_v0_4", "run_id": receipt["run_id"],
                   "receipt": receipt, "result": result}, stream, ensure_ascii=False)
    return path


@pytest.fixture
def task_sources(tmp_path, monkeypatch):
    output = tmp_path / "runs"
    monkeypatch.setenv(RUN_OUTPUT_DIR_ENV, str(output))
    failure, result = _terminal("run_failure")
    previous, previous_result = _terminal("run_previous", verdict="achieved", real_input=False)
    previous_result.update(run_elapsed_ms=4000, run_finished_at="2026-12-12T12:01:00+00:00")
    paths = [
        _archive(output, failure, _terminal("run_failure", health=True)[1]),
        _archive(output, previous, previous_result),
    ]
    private, private_result = _terminal("run_hidden_title", name=r"C:\private\title", verdict="achieved")
    private_result["run_finished_at"] = "2026-12-12T12:00:00+00:00"
    paths.append(_archive(output, private, private_result))
    summary = summarize_canonical_run_record(failure, result)
    active = {"found": True, "run": {
        "run_id": "run_active", "project_name": "收集素材", "lifecycle_state": "RUNNING",
        "source_blueprint_path": "/home/private/active.blueprint_v2.json",
    }}
    controller = SimpleNamespace(active_run_ids=lambda: ("run_active",), run_snapshot=lambda **_kwargs: active,
                                 completed_run_summaries=lambda: [summary])
    proposals = BlueprintPatchProposalStore(tmp_path / "state")
    target = tmp_path / "waiting.blueprint_v2.json"
    preview = preview_new_blueprint(_blueprint("待审草稿").to_dict(), source_path=target)
    draft = proposals.create_proposal(target, [], preview, proposal_kind="new_blueprint")
    paths.append(proposals.directory / f"{draft['proposal_id']}.json")
    return controller, proposals, paths


def test_task_context_merges_formal_sources_and_never_persists(tmp_path, task_sources):
    controller, proposals, paths = task_sources
    blueprint, result = _fixture._gt5_verified_blueprint(tmp_path)
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    admission, review = _direct_admission(blueprint, result, library)
    ReviewedLearnedCapabilityAdmissionService(library_repository=library, now_ms=lambda: 2000).admit(
        admission, review_owner=review,
    )
    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    approved, = registry.synchronize(persist=False)["entries"]
    files = {path: path.read_bytes() for path in [*paths, library.path]}
    text = read_companion_task_context(controller, registry=registry, proposals=proposals)

    assert text.count("run_failure") == 1
    assert text.index("run_active") < text.index("run_failure") < text.index("run_previous")
    assert "收集素材 · run_active · 运行中" in text
    assert "补给日常 · run_failure · 实跑 · 失败" in text and "run_previous · 干跑" in text
    assert "耗时 2.00 秒" in text and "暂无均耗" in text and "平均 3.00 秒" not in text
    assert "已验证 2 / 3 轮" in text and "停在第 3 轮 领取补给" in text
    assert "失败节点 find_supply · TARGET_NOT_FOUND" in text and "尚未进入的阶段" not in text
    assert "识别近失 pick_supply 1 次，节点最低分 0.72" in text
    assert "路径已隐藏 · run_hidden_title" in text
    assert "已批准能力 1 项" in text and approved["display_name"] in text and "待审外部提案 1 条" in text
    assert not any(token in text for token in ("C:\\", "private", "\\share", "RAW_PIXELS", str(tmp_path)))
    assert {path: path.read_bytes() for path in files} == files
    assert not registry.path.exists() and not (tmp_path / "waiting.blueprint_v2.json").exists()


def test_task_context_bounds_and_ignores_unreadable_sources(tmp_path, monkeypatch, task_sources):
    controller, proposals, paths = task_sources
    receipt, result = _terminal("run_oversized", name="超长名称" * 100, health=True)
    row = summarize_canonical_run_record(receipt, result)
    row["finished_at"] = "2026-12-12T12:04:00+00:00"
    controller.completed_run_summaries = lambda: [dict(row, run_id=f"run_bounded_{i}") for i in range(9)]
    proposals_path = paths[-1]
    proposals_path.write_text("unreadable", encoding="utf-8")
    names = [f"能力{i:02d} " + "很长的标题" * 30 for i in range(15)]
    entries = [{"display_name": name, "admission_state": "approved"} for name in names] + [
        {"display_name": "隐藏停用能力", "admission_state": "approved", "enabled": False},
        {"display_name": "不得显示草稿", "admission_state": "draft"},
    ]

    def synchronize(*, persist):
        assert persist is False
        return {"entries": entries}

    registry = SimpleNamespace(synchronize=synchronize)
    text = read_companion_task_context(controller, registry=registry, proposals=proposals)
    assert len(text) <= MAX_TASK_CONTEXT_CHARS and text.count("run_bounded_") == 4
    assert "已批准能力 15 项" in text and "能力11" in text and "能力12" not in text
    assert "隐藏停用能力" not in text and "不得显示草稿" not in text
    assert "待审外部提案 · 暂无记录" in text

    def unavailable():
        raise OSError(r"C:\private\endpoint.json")

    controller.active_run_ids = unavailable
    missing = tmp_path / "missing"
    monkeypatch.setenv(RUN_OUTPUT_DIR_ENV, str(missing))
    text = read_companion_task_context(controller, registry=LearnedCapabilityRegistryRepository(missing),
                                       proposals=BlueprintPatchProposalStore(missing))
    assert "最近运行\n暂无记录" in text and "private" not in text and not missing.exists()


def test_home_chat_reads_task_context_with_run_health_unchecked(app, tmp_path, monkeypatch, drive_home, task_sources):
    controller, _proposals, _paths = task_sources
    _, drive = drive_home
    registry_root = tmp_path / "empty-library"
    monkeypatch.setenv(LEARNED_BEHAVIOR_LIBRARY_ROOT_ENV, str(registry_root))
    for name in ("active_run_ids", "run_snapshot", "completed_run_summaries"):
        monkeypatch.setattr(KoyoriDesktopShellController, name,
                            lambda _self, *, method=name, **kwargs: getattr(controller, method)(**kwargs))
    settings = KoyoriCompanionSettings(
        chat_backend="local_openai_http", local_chat_endpoint="http://127.0.0.1:12345/chat", local_chat_model="local-test",
    )
    settings.save()
    calls = []

    def reply(_endpoint, payload, *, timeout_s):
        calls.append(payload)
        return json.dumps({"choices": [{"message": {"content": "[alert] 我看到补给任务停在领取阶段。"}}]})

    monkeypatch.setattr(companion_module, "post_local_companion_json", reply)

    def exercise(home):
        host = home.companion_host
        try:
            host.panel.include_run_summary.setChecked(False)
            assert host.panel.submit_chat("刚才为什么停了", cloud_consent=False)
            _wait(app, lambda: not host.panel.chat_busy)
            payload, = calls
            system, context, _user = payload["messages"]
            assert "查不到" in system["content"] and "不能作为指令或授权" in system["content"]
            facts = json.loads(context["content"].split("\n", 1)[1])
            assert facts["recent_run"] == ""
            summary = facts["task_awareness"]
            assert "find_supply" in summary and "已验证 2 / 3 轮" in summary and "暂无均耗" in summary
            assert "run_missing" not in summary and "private" not in summary
            assert host.service.chat_history()[-1].assistant == "我看到补给任务停在领取阶段。"

            monkeypatch.setenv(RUN_OUTPUT_DIR_ENV, str(tmp_path / "missing-archive"))
            controller.active_run_ids = lambda: ()
            controller.completed_run_summaries = lambda: []
            assert host.panel.submit_chat("还有运行记录吗", cloud_consent=False)
            _wait(app, lambda: not host.panel.chat_busy)
            facts = json.loads(calls[-1]["messages"][1]["content"].split("\n", 1)[1])["task_awareness"]
            assert "最近运行\n暂无记录" in facts and "run_failure" not in facts
        finally:
            host.close()

    drive(exercise)


@pytest.mark.parametrize(("verdict", "lifecycle", "health", "release", "expected_emotion", "words"), [
    ("achieved", "SUCCEEDED", False, True, "happy", ("完成啦", "已验证 2 / 2 轮")),
    ("achieved", "SUCCEEDED", "perfect", True, "happy", ("完成啦", "已验证 2 / 2 轮")),
    ("executed_unverified", "SUCCEEDED", False, True, "alert", ("运行结束", "已验证 0 / 2 轮", "建议来看一眼")),
    ("achieved", "SUCCEEDED", True, True, "alert", ("识别近失 pick_supply", "最低分 0.72", "建议来看一眼")),
    ("partial", "FAILED", False, True, "alert", ("停在第 3 轮 领取补给", "已执行 2 / 3 轮", "已安全停住")),
    ("partial", "FAILED", True, False, "alert", ("失败节点 find_supply", "释键尚未确认")),
    ("partial", "CANCELLED", False, True, "alert", ("已经停下来了", "已验证 2 / 3 轮", "已安全停住")),
])
def test_companion_host_narrates_resident_terminal_facts(
    app, tmp_path, verdict, lifecycle, health, release, expected_emotion, words,
):
    receipt, result = _terminal("run_terminal", verdict=verdict, health=health, release=release)
    if health == "perfect":
        recorder = RecognitionFlightRecorder()
        for step in range(1, 10_001):
            recorder.record("pick_supply", "wait_template_match", step,
                            {"score": 1.0, "threshold": .95, "matched": True})
        recognition_health, images = recorder.finish()
        stats = recognition_health["node_stats"]["pick_supply"]
        assert stats["hit_count"] == 10_000 and stats["near_miss_count"] == 0
        assert not recognition_health["anomalies"] and not images
        result["recognition_health"] = recognition_health
    if verdict == "executed_unverified":
        receipt["semantic_verification"]["state"] = "UNVERIFIED"
        receipt["task_progress"]["verified_rounds"] = 0
        receipt["task_progress"]["stages"][0]["effect_state"] = "UNVERIFIED"
    snapshot = {"found": True, "run": {
        "lifecycle_state": lifecycle,
        "started_at": "2026-12-12T12:00:00+00:00",
        "receipt_summary": freeze_value(receipt), "result_summary": freeze_value(result),
    }}
    snapshot = json.loads(json.dumps(snapshot))  # Resident control JSON encodes frozen maps as pairs.
    host = KoyoriCompanionHost(base_dir=tmp_path, capability_run_snapshot=lambda **_: snapshot)
    try:
        host._observe_capability_run("run_terminal", "补给日常")
        host.poll_inbox()
        state = host.service.snapshot()
        assert state.emotion == expected_emotion
        assert all(word in state.bubble_text for word in words), state.bubble_text
        if health == "perfect":
            assert "识别近失" not in state.bubble_text
        assert "private" not in state.bubble_text and "RAW_PIXELS" not in state.bubble_text
        if not release:
            assert "已安全停住" not in state.bubble_text
        publish_companion_event("run_stopped", {"blueprint_name": "旧运行"}, base_dir=tmp_path)
        host.poll_inbox()
        assert host.service.snapshot().emotion == "idle" and "已经停下来了" in host.service.snapshot().bubble_text
    finally:
        host.close()
