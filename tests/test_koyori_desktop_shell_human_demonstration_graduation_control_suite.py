from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest

from automation_studio.koyori_desktop_shell_controller import (
    DESKTOP_SHELL_CONTROLLER_CONTRACT,
    KoyoriDesktopShellController,
)
from automation_studio.resident_local_control import (
    CONTROL_COGNITION_SEMANTIC_COMPOSITION,
    CONTROL_CONFIGURE_OBSERVATION,
    CONTROL_COGNITION_SEMANTIC_COMPOSITION_ADMIT,
    CONTROL_LEARNED_CAPABILITY_ADMISSION_SUBMIT,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_GROUNDING_SUBMIT,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_PENDING_GROUNDING,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_REVIEW_SUBMIT,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_ARM,
    CONTROL_OBSERVE_ONCE,
    CONTROL_SUBMIT_SAVED_BLUEPRINT,
)
from automation_studio.resident_application_host import ResidentApplicationHost
import automation_studio.resident_application_host as resident_host_module

from tests.test_hd12b_resident_learned_capability_grounding_verification import (
    _assessment,
    _service,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class FakeClient:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def request(self, operation: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        self.calls.append((operation, dict(payload or {})))
        if not self.responses:
            raise AssertionError(f"unexpected request: {operation}")
        return self.responses.pop(0)


def _ok(result: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "reason": "CONTROL_OK", "result": result}


def _controller(tmp_path: Path, client: FakeClient, monkeypatch: pytest.MonkeyPatch) -> KoyoriDesktopShellController:
    controller = KoyoriDesktopShellController(project_root=PROJECT_ROOT, state_dir=tmp_path / "resident_state")
    monkeypatch.setattr(controller, "_client", lambda: client)
    return controller


def test_resident_mints_fresh_semantic_goal_context_from_current_observation_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Snapshot:
        source_blueprint_path = str(tmp_path / "scene.blueprint_v2.json")

    class _Environment:
        def snapshot(self):
            return _Snapshot()

        def close(self):
            return None

    monkeypatch.setattr(
        resident_host_module,
        "_project_environment_contract_id",
        lambda path, *, window_target_snapshot=None: "env.shell.scene" if str(path) else "",
    )
    host = ResidentApplicationHost(journal_path=None, environment_context=_Environment())  # type: ignore[arg-type]
    try:
        first = host.begin_fresh_cognition_applicability_context()
        assert first is not None
        assert first.goal_id.startswith("resident.semantic.goal.")
        assert first.environment_contract_id == "env.shell.scene"
        assert first.learning_scope_id
        assert first.source_kind == "resident_fresh_semantic_goal_context"
        assert host.current_cognition_applicability_context() == first

        second = host.begin_fresh_cognition_applicability_context()
        assert second is not None
        assert second.goal_id != first.goal_id
        assert host.current_cognition_applicability_context() == second
    finally:
        host.shutdown()



def test_resident_projects_environment_contract_from_readonly_observer_profile_scope() -> None:
    source = PROJECT_ROOT / "examples" / "koyori_hd_graduation_panel_semantic_observation.blueprint_v2.json"
    assert resident_host_module._project_environment_contract_id(source) == "env.ui.panel_control.v1"


def test_resident_observation_environment_projection_fails_closed_on_ambiguous_profile_scopes(
    tmp_path: Path,
) -> None:
    source = tmp_path / "ambiguous_observation.blueprint_v2.json"
    source.write_text(
        """{
  "schema": "blueprint_v2",
  "schema_version": 1,
  "name": "Ambiguous Observation",
  "entry_node": "start",
  "settings": {},
  "nodes": [
    {"id": "start", "spec": "core.start", "title": "Start", "position": {"x": 0.0, "y": 0.0}, "params": {}, "enabled": true, "note": "", "ui": {}}
  ],
  "edges": [],
  "resources": [
    {"id": "observer:a", "resource_type": "observer_profile", "name": "A", "value": {"scope": {"environment_contract_id": "env.a"}}, "note": ""},
    {"id": "observer:b", "resource_type": "observer_profile", "name": "B", "value": {"scope": {"environment_contract_id": "env.b"}}, "note": ""}
  ],
  "groups": [],
  "watchers": [],
  "meta": {}
}
""",
        encoding="utf-8",
    )
    assert resident_host_module._project_environment_contract_id(source) == ""

def test_candidate_readonly_projection_exposes_only_context_needed_for_human_authoring(tmp_path: Path) -> None:
    service, source_set_hash, source, _, _ = _service(tmp_path, tag="shell-suite-context")
    pending = service.pending_grounding(source_set_hash=source_set_hash)
    assert pending["candidate_count"] == 1
    item = pending["candidates"][0]
    assessment = _assessment(source)
    assert item["source_capability_candidate_admission_assessment_id"] == assessment[
        "capability_candidate_admission_assessment_id"
    ]
    assert item["source_capability_candidate_proposal_id"] == assessment[
        "source_capability_candidate_proposal_id"
    ]
    assert item["candidate_precondition_state_predicate_proposal_id"]
    assert item["candidate_post_effect_state_predicate_proposal_id"]
    assert item["candidate_precondition_normalized_human_literal"]
    assert item["candidate_post_effect_normalized_human_literal"]
    assert isinstance(item["human_semantic_labels"], list)
    assert "source_hd10a_projections" not in item
    assert "capability_candidate_proposals" not in item


def test_shell_generated_hd10c_and_hd10d_templates_are_accepted_by_existing_services(tmp_path: Path) -> None:
    service, source_set_hash, source, _, _ = _service(tmp_path, tag="shell-suite-template")
    pending = service.pending_grounding(source_set_hash=source_set_hash)
    candidate = dict(pending["candidates"][0])
    resolutions = KoyoriDesktopShellController.build_hd10c_grounding_template(
        candidate=candidate,
        capability_id="capability.shell.panel",
        intent_family="open_panel",
        environment_contract_id="env.test.panel",
        learning_scope_id="scope.test",
        composition_family="ui_interaction",
        scene_path="ui.panel.open",
        before_expected=False,
        after_expected=True,
        side_effect_policy="OBSERVE",
    )
    grounded = service.submit_grounding(
        source_set_hash=source_set_hash,
        source_capability_candidate_admission_assessment_id=candidate[
            "source_capability_candidate_admission_assessment_id"
        ],
        source_capability_candidate_proposal_id=candidate["source_capability_candidate_proposal_id"],
        authority_kind="explicit_human_authoring",
        authority_reference="koyori.desktop_shell.test",
        evidence_refs=("human:shell-suite",),
        resolutions=resolutions,
    )
    assert grounded["hd10c_authoritative_grounding_performed"] is True

    pending_after = service.pending_grounding(source_set_hash=source_set_hash)
    grounded_candidate = dict(pending_after["candidates"][0])
    assert grounded_candidate["hd10c_grounded"] is True
    reviews = KoyoriDesktopShellController.build_hd10d_review_template(grounded_candidate)
    reviewed = service.submit_review(
        source_set_hash=source_set_hash,
        source_capability_candidate_grounding_resolution_id=grounded_candidate["hd10c_resolution_id"],
        authority_kind="explicit_human_review",
        authority_reference="koyori.desktop_shell.test.review",
        evidence_refs=("human:shell-suite-review",),
        reviews=reviews,
    )
    assert reviewed["explicit_review_performed"] is True
    assert reviewed["hd10e_admission_performed"] is False


def test_shell_hd10c_template_omits_blank_optional_learning_scope_and_remains_accepted(tmp_path: Path) -> None:
    service, source_set_hash, source, _, _ = _service(tmp_path, tag="shell-suite-optional-scope")
    pending = service.pending_grounding(source_set_hash=source_set_hash)
    candidate = dict(pending["candidates"][0])
    resolutions = KoyoriDesktopShellController.build_hd10c_grounding_template(
        candidate=candidate,
        capability_id="learned.capability.open_panel",
        intent_family="open_panel",
        environment_contract_id="env.ui.panel_control.v1",
        learning_scope_id="",
        composition_family="ui_interaction",
        scene_path="ui.panel.open",
        before_expected=False,
        after_expected=True,
        side_effect_policy="SEND_INPUT",
    )
    applicability = resolutions["applicability_contract_grounding"]["applicability"]
    assert "learning_scope_id" not in applicability
    grounded = service.submit_grounding(
        source_set_hash=source_set_hash,
        source_capability_candidate_admission_assessment_id=candidate[
            "source_capability_candidate_admission_assessment_id"
        ],
        source_capability_candidate_proposal_id=candidate["source_capability_candidate_proposal_id"],
        authority_kind="explicit_human_authoring",
        authority_reference="koyori.desktop_shell.test.optional_scope",
        evidence_refs=("human:shell-suite-optional-scope",),
        resolutions=resolutions,
    )
    assert grounded["hd10c_authoritative_grounding_performed"] is True


def test_controller_configures_readonly_observation_and_lets_resident_own_fresh_goal_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient([
        _ok({"configured_mode": "ON_DEMAND", "source_blueprint_path": str(tmp_path / "scene.json")}),
        _ok({
            "activated": True,
            "goal_identity_product_owned": True,
            "product_goal_context": {
                "goal_id": "resident.semantic.goal.1",
                "environment_contract_id": "env.scene",
                "learning_scope_id": "scope.scene",
            },
        }),
    ])
    controller = _controller(tmp_path, client, monkeypatch)
    controller.configure_observation(source_blueprint_path=tmp_path / "scene.json")
    result = controller.activate_semantic_reuse(
        goal_predicate={
            "kind": "scene_state_predicate",
            "scene_path": "ui.panel.open",
            "operator": "eq",
            "expected": True,
            "require_fresh": True,
        },
        goal_intent="open_panel",
        composition_family="ui_interaction",
        side_effect_policy="SEND_INPUT",
    )
    assert result["goal_identity_product_owned"] is True
    assert [name for name, _ in client.calls] == [
        CONTROL_CONFIGURE_OBSERVATION,
        CONTROL_COGNITION_SEMANTIC_COMPOSITION,
    ]
    semantic_payload = client.calls[1][1]
    assert "goal_ref" not in semantic_payload
    assert semantic_payload["goal_intent"] == "open_panel"


def test_controller_uses_existing_typed_controls_for_candidate_verification_admission_and_reuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient([
        _ok({"candidate_count": 1, "candidates": []}),
        _ok({"hd10c_authoritative_grounding_performed": True}),
        _ok({"explicit_review_performed": True}),
        _ok({"arm_id": "arm.1"}),
        _ok({"accepted": True}),
        _ok({"activated": True}),
        _ok({"admitted": True, "materialized": True}),
        _ok({"accepted": True, "run_id": "run.1"}),
        _ok({"ok": True, "scene_state": {"ui": {"panel": {"open": False}}}}),
    ])
    controller = _controller(tmp_path, client, monkeypatch)

    assert controller.candidate_pending_grounding()["candidate_count"] == 1
    controller.submit_candidate_grounding(
        source_set_hash="sha256:" + "1" * 64,
        source_capability_candidate_admission_assessment_id="assessment.1",
        source_capability_candidate_proposal_id="proposal.1",
        resolutions={"stable_capability_identity_assignment": {"capability_id": "capability.1"}},
        evidence_refs=("human:1",),
    )
    controller.submit_candidate_review(
        source_set_hash="sha256:" + "1" * 64,
        source_capability_candidate_grounding_resolution_id="resolution.1",
        reviews={"capability_boundary_verification": {"decision": "verified_semantic_boundary"}},
        evidence_refs=("human:2",),
    )
    controller.arm_candidate_verification(
        source_set_hash="sha256:" + "1" * 64,
        source_capability_candidate_grounding_resolution_id="resolution.1",
        blueprint_path=tmp_path / "a.blueprint_v2.json",
    )
    controller.submit_admission(
        source_set_hash="sha256:" + "1" * 64,
        source_hd10d_projection_hash="sha256:" + "2" * 64,
        source_capability_candidate_verified_evidence_binding_id="binding.1",
        decision="approve",
    )
    controller.activate_semantic_reuse(
        goal_ref="goal.1",
        goal_predicate={"kind": "scene_state_predicate", "scene_path": "ui.panel.open", "operator": "eq", "expected": False, "require_fresh": True},
        goal_intent="open_panel",
        composition_family="ui_interaction",
        side_effect_policy="SEND_INPUT",
    )
    controller.admit_semantic_reuse()
    controller.submit_saved_blueprint(project_path=tmp_path / "a.blueprint_v2.json", approved_real_input=True)
    observed = controller.observe_once()
    assert observed["scene_state"]["ui"]["panel"]["open"] is False

    admission_payload = client.calls[4][1]
    assert admission_payload["authority_kind"] == "explicit_human_approval"
    assert admission_payload["authority_reference"] == "koyori.desktop_shell.hd10e"

    operations = [name for name, _ in client.calls]
    assert operations == [
        CONTROL_LEARNED_CAPABILITY_CANDIDATE_PENDING_GROUNDING,
        CONTROL_LEARNED_CAPABILITY_CANDIDATE_GROUNDING_SUBMIT,
        CONTROL_LEARNED_CAPABILITY_CANDIDATE_REVIEW_SUBMIT,
        CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_ARM,
        CONTROL_LEARNED_CAPABILITY_ADMISSION_SUBMIT,
        CONTROL_COGNITION_SEMANTIC_COMPOSITION,
        CONTROL_COGNITION_SEMANTIC_COMPOSITION_ADMIT,
        CONTROL_SUBMIT_SAVED_BLUEPRINT,
        CONTROL_OBSERVE_ONCE,
    ]
    run_payload = client.calls[7][1]["run"]
    # The Shell expresses one explicit request for live execution; the canonical
    # application service is the authority that resolves the Saved Blueprint's
    # bounded/supervised/atomic policy family.  Do not freeze the historical
    # UI-side approved_real_input mode here.
    assert run_payload["execution_mode"] == "live_auto"
    assert run_payload["operator_confirmed_real_input"] is True
    assert run_payload["emergency_stop_armed"] is True
    assert run_payload["human_takeover_priority"] is True


def test_control_suite_ui_covers_full_human_graduation_surface_without_exam_specific_branching() -> None:
    path = PROJECT_ROOT / "automation_studio" / "koyori_desktop_shell.py"
    source = path.read_text(encoding="utf-8")
    ast.parse(source)
    required = (
        "人工示教学习控制中心",
        "① 总览 / 下一步",
        "② 确认动作含义",
        "③ 审核动作与蓝图草稿",
        "④ 验证与能力入库",
        "⑤ 复用已学能力",
        "读取当前场景",
        "准备语义审核",
        "准备实现审核",
        "开启单次实跑验证授权",
        "撤回验证授权",
        "批准并安装到能力库",
        "查找并评估适用能力",
        "核准方案并生成蓝图",
        "选择观察蓝图",
        "配置只读观察",
        "当前目标 {context.get('goal_id')}",
        "学习审核",
    )
    for token in required:
        assert token in source
    assert "Koyori Human Demonstration Graduation Target" not in source
    assert "goal.koyori.shell" not in source
    assert "tools/hd" not in source
    assert "run_hd" not in source


def test_control_suite_keeps_execution_authority_out_of_detachable_shell() -> None:
    controller_source = (PROJECT_ROOT / "automation_studio" / "koyori_desktop_shell_controller.py").read_text(encoding="utf-8")
    shell_source = (PROJECT_ROOT / "automation_studio" / "koyori_desktop_shell.py").read_text(encoding="utf-8")
    ast.parse(controller_source)
    ast.parse(shell_source)
    forbidden_imports = (
        "runtime_plan.runner",
        "canonical_application_run_service",
        "input_ownership",
        "capture_service",
        "learned_capability_registry",
        "model_provider",
    )
    for source in (controller_source, shell_source):
        tree = ast.parse(source)
        imported: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.append(str(node.module or ""))
        lowered = "\n".join(imported).lower()
        for token in forbidden_imports:
            assert token not in lowered
    assert "no_direct_runner" in DESKTOP_SHELL_CONTROLLER_CONTRACT
    assert "no_capture" in DESKTOP_SHELL_CONTROLLER_CONTRACT
    assert "no_direct_input" in DESKTOP_SHELL_CONTROLLER_CONTRACT


def test_master_focused_launcher_is_ascii_crlf_single_command_and_never_runs_hd_tools() -> None:
    path = PROJECT_ROOT / "scripts" / "run_koyori_desktop_shell_human_demonstration_graduation_control_suite_focused_keep_open.bat"
    raw = path.read_bytes()
    assert raw.isascii()
    assert b"\r\n" in raw
    assert b"\n" not in raw.replace(b"\r\n", b"")
    assert b"^" not in raw
    text = raw.decode("ascii")
    assert ".venv\\Scripts\\python.exe" in text
    assert "test_koyori_desktop_shell_human_demonstration_graduation_control_suite.py" in text
    assert "run_hd" not in text.lower()
    assert "tools\\hd" not in text.lower()


def test_graduation_exam_operator_instructions_use_desktop_shell_not_broken_cli_stop_path() -> None:
    source = (PROJECT_ROOT / "tools" / "human_demonstration_learning_chapter_graduation_exam.py").read_text(encoding="utf-8")
    assert "Koyori Desktop Shell" in source
    assert "Learning Control Center" in source
    assert "Ctrl+Alt+Shift+F10" in source
    assert "resident_local_control_cli learning-stop" not in source


def test_control_center_overview_uses_cohort_ready_progress_not_global_source_count() -> None:
    source = (PROJECT_ROOT / "automation_studio" / "koyori_desktop_shell.py").read_text(encoding="utf-8")
    assert "largest_ready_cohort_size" in source
    assert "projection_failed_count" in source
    assert "相同意图的示教最多已有" in source


def test_candidate_lifecycle_reads_and_mutations_use_bounded_product_timeouts_without_widening_health_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient([
        _ok({"candidate_count": 1, "candidates": []}),
        _ok({"hd10c_authoritative_grounding_performed": True}),
        _ok({"explicit_review_performed": True}),
        _ok({"arm_id": "arm.1"}),
        _ok({"disarmed": True}),
        _ok({"admitted": True}),
    ])
    client.timeout_s = 0.35  # type: ignore[attr-defined]
    controller = KoyoriDesktopShellController(
        project_root=PROJECT_ROOT,
        state_dir=tmp_path / "resident_state",
        control_timeout_s=0.35,
        lifecycle_read_timeout_s=5.0,
        authoritative_control_timeout_s=8.0,
    )
    monkeypatch.setattr(controller, "_client", lambda: client)

    # Durable candidate/admission reads may load/validate projection artifacts and
    # must not false-timeout on the 350 ms health/foreground budget.
    controller.candidate_pending_grounding()
    assert client.timeout_s == 5.0  # type: ignore[attr-defined]

    controller.submit_candidate_grounding(
        source_set_hash="sha256:" + "1" * 64,
        source_capability_candidate_admission_assessment_id="assessment.1",
        source_capability_candidate_proposal_id="proposal.1",
        resolutions={"stable_capability_identity_assignment": {"capability_id": "capability.1"}},
    )
    assert client.timeout_s == 8.0  # type: ignore[attr-defined]

    # Reset the fake client's transport timeout to model a fresh _client() per request.
    client.timeout_s = 0.35  # type: ignore[attr-defined]
    controller.submit_candidate_review(
        source_set_hash="sha256:" + "1" * 64,
        source_capability_candidate_grounding_resolution_id="resolution.1",
        reviews={"capability_boundary_verification": {"decision": "verified_semantic_boundary"}},
    )
    assert client.timeout_s == 8.0  # type: ignore[attr-defined]

    client.timeout_s = 0.35  # type: ignore[attr-defined]
    controller.arm_candidate_verification(
        source_set_hash="sha256:" + "1" * 64,
        source_capability_candidate_grounding_resolution_id="resolution.1",
        blueprint_path=tmp_path / "candidate.blueprint_v2.json",
    )
    assert client.timeout_s == 8.0  # type: ignore[attr-defined]

    client.timeout_s = 0.35  # type: ignore[attr-defined]
    controller.disarm_candidate_verification(arm_id="arm.1")
    assert client.timeout_s == 8.0  # type: ignore[attr-defined]

    client.timeout_s = 0.35  # type: ignore[attr-defined]
    controller.submit_admission(
        source_set_hash="sha256:" + "1" * 64,
        source_hd10d_projection_hash="sha256:" + "2" * 64,
        source_capability_candidate_verified_evidence_binding_id="binding.1",
        decision="approve",
    )
    assert client.timeout_s == 8.0  # type: ignore[attr-defined]
    assert controller.control_timeout_s == 0.35
    assert controller.lifecycle_read_timeout_s == 5.0
    assert controller.authoritative_control_timeout_s == 8.0
