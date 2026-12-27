"""G03 prepared execution over real owners; SDK/model/native API are isolated.

These tests prove timing and control-description boundaries, not instance-effect
qualification or real Windows input acceptance.
"""
import time

import pytest

from test_game_observation_g03 import target_product, saved_recognition, _admit, _preview, _invoke


def _assert_host_quiescent(product):
    # Terminal application receipts precede the Host's asynchronous final
    # projection. Observe the same Owner; never wake, cancel or retry it here.
    deadline = time.monotonic() + 1
    while product.host.health().active_run_id and time.monotonic() < deadline:
        time.sleep(.01)
    assert not product.host.health().active_run_id


def test_static_preparation_longer_than_ttl_precedes_exact_run_before(target_product, monkeypatch, record_property):
    p = target_product
    _admit(p)
    preview = _preview(p)
    times = {}
    samples = []
    original_build = p.app._build_application_services
    original_observe = p.host.observe_environment_fresh_once

    def build(request):
        times["static_start"] = time.monotonic()
        time.sleep(1.05)
        value = original_build(request)
        times["static_end"] = time.monotonic()
        return value

    def observe():
        value = original_observe()
        samples.append(value.scene_state)
        return value

    monkeypatch.setattr(p.app, "_build_application_services", build)
    monkeypatch.setattr(p.host, "observe_environment_fresh_once", observe)
    p.behavior["before_issue"] = lambda: times.setdefault("pre_issue", time.monotonic())
    result = _invoke(p, preview)
    assert p.calls == ["key_press"], result
    assert result["input_cleanup"]["body_clean"]
    before = samples[0]
    captured = before["perception"]["frame_manifest"]["captured_at_monotonic"]
    assert times["static_end"] - times["static_start"] > 1
    assert times["static_end"] <= captured <= times["pre_issue"] <= before["expires_at_ms"] / 1000
    assert before["expires_at_ms"] - before["observed_at_ms"] == 1000
    record_property("static_preparation_ms", 1000 * (times["static_end"] - times["static_start"]))
    record_property("capture_to_pre_issue_ms", 1000 * (times["pre_issue"] - captured))
    record_property("expiry_margin_ms", before["expires_at_ms"] - times["pre_issue"] * 1000)
    # Preserve the real handoff evidence for the separate instance-contract
    # review; a scene-level successful effect does not establish Track continuity.
    post = samples[-1]
    record_property("before_materialization", before["perception"]["frame_manifest"]["materialization_id"])
    record_property("post_materialization", post["perception"]["frame_manifest"]["materialization_id"])
    record_property("selected_track_in_post", any(
        e.get("track_id") == result["target"]["track_id"] for e in post.get("entities", [])))
    proof = result["verification"]["causal_verification"]
    assert proof["run_id"] == result["run_id"] == result["run"]["receipt"]["run_id"]
    assert result["pre_frame_id"] == before["frame_id"]
    assert result["verification"]["observation_identity"]["baseline_scene_frame_id"] == before["frame_id"]
    # The original Owner checks the retained exact-Run baseline, not a test pin.
    p.host.revalidate_postcondition_evidence(result["run_id"], expected_verification=result["verification"])
    assert not p.host.health().active_run_id
    assert result["automatic_retry"] is False


def test_actual_expiry_at_native_boundary_still_issues_nothing(target_product):
    p = target_product
    _admit(p)
    preview = _preview(p)
    p.behavior["before_issue"] = lambda: time.sleep(1.05)
    result = _invoke(p, preview)
    assert result["status"] == "ADMISSION_REJECTED", result
    assert not result["executed"]
    assert p.calls == []
    assert result["input_cleanup"]["body_clean"]
    # Canonical terminal/release evidence can precede the Host thread's final
    # projection. Wait only for this same Owner's bounded natural cleanup.
    _assert_host_quiescent(p)
    assert result["automatic_retry"] is False


def test_cancel_during_static_preparation_cannot_acquire_or_pin_before(target_product, monkeypatch):
    p = target_product
    _admit(p)
    preview = _preview(p)
    original_build = p.app._build_application_services
    original_observe = p.host.observe_environment_fresh_once
    calls = []

    def build(request):
        value = original_build(request)
        p.service.cancel_target_skill_invocation(preview_ref=preview["preview_ref"])
        return value

    def observe():
        calls.append("fresh")
        return original_observe()

    monkeypatch.setattr(p.app, "_build_application_services", build)
    monkeypatch.setattr(p.host, "observe_environment_fresh_once", observe)
    result = _invoke(p, preview)
    assert result["status"] == "ADMISSION_REJECTED", result
    assert not result["executed"]
    assert calls == []
    assert p.calls == []
    assert "pre_frame_id" not in result
    _assert_host_quiescent(p)


def test_key_only_target_selection_never_claims_direction_or_task_completion(target_product):
    p = target_product
    _admit(p)
    preview = _preview(p)
    assert preview["skills"][0]["control_semantics"]["target_directed"] is False
    assert "不会因选中目标自动瞄准" in preview["skills"][0]["control_semantics"]["description"]
    result = _invoke(p, preview)
    assert result["control_semantics"]["target_directed"] is False
    assert result["task_progress"]["evaluated"] is False
    assert p.calls == ["key_press"]


def test_qt_confirmation_explains_key_only_control(target_product, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QTreeWidgetItem, QMessageBox
    from automation_studio.ui_qt.gameplay_target_skill import GameplayTargetSkillDialog

    p = target_product
    _admit(p)
    preview = _preview(p)
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(GameplayTargetSkillDialog, "refresh", lambda self: None)
    dialog = GameplayTargetSkillDialog(object())
    try:
        dialog.preview = preview
        item = QTreeWidgetItem([preview["skills"][0]["display_name"]])
        item.setData(0, Qt.ItemDataRole.UserRole, preview["skills"][0])
        dialog.skills.addTopLevelItem(item)
        dialog.skills.setCurrentItem(item)
        assert "不会因选中目标自动瞄准" in dialog.effect.text()
        questions = []
        monkeypatch.setattr(QMessageBox, "question", lambda *args: questions.append(args[2]) or QMessageBox.StandardButton.No)
        dialog.execute_once()
        assert "不会因选中目标自动瞄准" in questions[0]
        assert not dialog.busy
        assert p.calls == []
    finally:
        dialog.close()
        app.processEvents()
