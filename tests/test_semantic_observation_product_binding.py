from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
import tempfile
import threading
import time

from automation_studio.canonical_application_run_service import (
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.canonical_product_run_service_v4254 import V4254_MINIMAL_PROJECT
from automation_studio.approved_model_runtime_admission_v4253 import (
    _copy_fixture as _copy_v4253_runtime_fixture,
    _admit_ready_runtime_bindings as _admit_v4253_runtime_bindings,
)
from automation_studio.generic_capture_source_window_binding_v4246 import (
    _StaticProvider,
    _WindowService,
    _toy_window,
)
from automation_studio.product_window_target_binding import ProductWindowTargetAuthority
from automation_studio.resident_application_host import (
    HOST_HD12B_SEMANTIC_OBSERVATION_REQUIREMENT_UNSATISFIED,
    ResidentApplicationHost,
)
from automation_studio.resident_environment_context import (
    OBSERVATION_MODE_ON_DEMAND,
    ResidentEnvironmentContext,
)
from automation_studio.semantic_observation_product_contract import (
    inspect_semantic_observation_blueprint,
)

ROOT = Path(__file__).resolve().parents[1]
PANEL_OBSERVATION = ROOT / "examples" / "koyori_hd_graduation_panel_semantic_observation.blueprint_v2.json"
MODEL_OBSERVATION = ROOT / "examples" / "reactive_approved_model_resource_runtime_v4253.blueprint_v2.json"
EXECUTABLE = ROOT / V4254_MINIMAL_PROJECT
PANEL_TITLE = "Koyori Human Demonstration Graduation Target"
MODEL_TITLE = "Automation Studio V4.253 Approved Model Runtime Toy"


class _MemoryWindowTargetRepository:
    def __init__(self) -> None:
        self.state = {"revision": 0, "profiles": []}

    def load(self):
        return deepcopy(self.state)

    def compare_and_swap(self, state, *, expected_revision: int):
        assert int(self.state.get("revision", 0)) == int(expected_revision)
        self.state = deepcopy(dict(state))
        return deepcopy(self.state)

    def diagnostics(self):
        return {"kind": "memory", "revision": int(self.state.get("revision", 0))}


def _bound_product_target(service, target):
    authority = ProductWindowTargetAuthority(
        window_service=service,
        repository=_MemoryWindowTargetRepository(),
        now_ms=lambda: 12_345,
    )
    authority.bind_selected_window(
        target,
        profile_id="window.target:semantic-panel",
        display_name="Semantic Panel",
    )
    return authority


def _panel_pixels(*, open_panel: bool, layout: str = "A") -> bytes:
    width = height = 16
    pixels = [220, 60, 60] * (width * height)
    if open_panel:
        x0, y0 = ((1, 1) if layout == "A" else (7, 7))
        for y in range(y0, y0 + 8):
            for x in range(x0, x0 + 8):
                index = (y * width + x) * 3
                pixels[index:index + 3] = [32, 92, 255]
    return bytes(pixels)


def _panel_scene(*, open_panel: bool, layout: str = "A"):
    provider = _StaticProvider(
        "mss_window_client",
        width=16,
        height=16,
        rgb=_panel_pixels(open_panel=open_panel, layout=layout),
    )
    target = _toy_window(width=16, height=16, title=PANEL_TITLE, hwnd=12001)
    service = _WindowService([target])
    authority = _bound_product_target(service, target)
    with patch(
        "automation_studio.capture_backend_product.create_explicit_mss_provider",
        return_value=provider,
    ):
        context = ResidentEnvironmentContext(
            capture_window_service=service,
            window_target_lease_provider=authority.resolve_role_lease,
            window_target_lease_validator=authority.validate_runtime_lease,
            window_target_snapshot_provider=authority.snapshot,
        )
        context.configure(
            mode=OBSERVATION_MODE_ON_DEMAND,
            source_blueprint_path=PANEL_OBSERVATION,
        )
        return context.observe_once()


def _model_scene(rgb: tuple[int, int, int]):
    provider = _StaticProvider(
        "mss_window_client",
        width=16,
        height=16,
        rgb=bytes(rgb) * (16 * 16),
    )
    service = _WindowService([
        _toy_window(width=16, height=16, title=MODEL_TITLE, hwnd=12002)
    ])
    with tempfile.TemporaryDirectory(prefix="semantic_rm2_model_") as temp:
        project_path = _copy_v4253_runtime_fixture(Path(temp))
        _admit_v4253_runtime_bindings(
            project_path,
            reason="semantic resident model fixture explicit RM2 admission",
        )
        with patch(
            "automation_studio.capture_backend_product.create_explicit_mss_provider",
            return_value=provider,
        ):
            context = ResidentEnvironmentContext(capture_window_service=service)
            context.configure(
                mode=OBSERVATION_MODE_ON_DEMAND,
                source_blueprint_path=project_path,
            )
            return context.observe_once()


def test_normal_saved_blueprint_builtin_observer_produces_fresh_root_semantic_fact_with_negative_evidence() -> None:
    contract = inspect_semantic_observation_blueprint(PANEL_OBSERVATION).to_dict()
    assert contract["declared_semantic_scene_paths"] == ["ui.panel.open"]
    assert contract["model_resource_ids"] == []
    assert contract["capture_materialized"] is False
    assert contract["runner_authority"] is False
    assert contract["input_authority"] is False

    closed = _panel_scene(open_panel=False, layout="A")
    opened_a = _panel_scene(open_panel=True, layout="A")
    opened_b = _panel_scene(open_panel=True, layout="B")
    assert closed.ok is True
    assert opened_a.ok is True
    assert opened_b.ok is True
    assert closed.scene_state["fresh"] is True
    assert opened_a.scene_state["fresh"] is True
    assert opened_b.scene_state["fresh"] is True
    assert closed.scene_state["ui"]["panel"]["open"] is False
    assert opened_a.scene_state["ui"]["panel"]["open"] is True
    assert opened_b.scene_state["ui"]["panel"]["open"] is True
    assert closed.scene_state["evidence_ids"]
    assert opened_a.scene_state["evidence_ids"]
    assert opened_b.scene_state["evidence_ids"]


def test_independent_modelresource_backed_saved_blueprint_is_resident_reachable_with_different_semantic_path() -> None:
    contract = inspect_semantic_observation_blueprint(MODEL_OBSERVATION).to_dict()
    assert "facts.approved_model_signal" in contract["declared_semantic_scene_paths"]
    assert "model_resource:v4253_green_signal" in contract["model_resource_ids"]

    negative = _model_scene((255, 0, 0))
    positive = _model_scene((0, 255, 0))
    assert negative.ok is True
    assert positive.ok is True
    assert negative.scene_state["facts"]["approved_model_signal"] is False
    assert positive.scene_state["facts"]["approved_model_signal"] is True
    assert negative.scene_state["evidence_ids"]
    assert positive.scene_state["evidence_ids"]


class _ArmedIngress:
    def __init__(self, *, required_paths: tuple[str, ...]) -> None:
        self.required_paths = required_paths
        self.pending: set[str] = set()
        self.begin_calls: list[dict] = []
        self.complete_calls: list[dict] = []
        self.completed = threading.Event()

    def wants_canonical_run(self, source_blueprint_path) -> bool:
        return Path(source_blueprint_path).resolve() == EXECUTABLE.resolve()

    def canonical_run_observation_requirements(self, source_blueprint_path):
        return {
            "armed": self.wants_canonical_run(source_blueprint_path),
            "required_scene_paths": list(self.required_paths),
            "require_fresh": True,
        }

    def begin_canonical_run(self, *, run_id, source_blueprint_path, pre_scene_state, before_observation_context):
        self.pending.add(str(run_id))
        self.begin_calls.append({
            "run_id": str(run_id),
            "source_blueprint_path": str(source_blueprint_path),
            "pre_scene_state": deepcopy(dict(pre_scene_state)),
        })
        return {"accepted": True}

    def has_pending_canonical_run(self, run_id: str) -> bool:
        return str(run_id) in self.pending

    def complete_canonical_run(self, *, run_id, source_blueprint_path, canonical_receipt, post_scene_state, after_observation_context, application_run_owner):
        self.pending.discard(str(run_id))
        self.complete_calls.append({
            "run_id": str(run_id),
            "canonical_receipt": deepcopy(dict(canonical_receipt)),
            "post_scene_state": deepcopy(dict(post_scene_state)),
        })
        self.completed.set()
        return {"accepted": True}

    def abandon_canonical_run(self, *, run_id, reason):
        self.pending.discard(str(run_id))
        return {"abandoned": True, "reason": str(reason)}


def test_armed_verification_rejects_before_run_when_current_resident_observation_source_cannot_declare_required_semantic_path() -> None:
    from tests.test_phase15e_resident_environment_observation_context import _FakeSessionFactory

    factory = _FakeSessionFactory()
    context = ResidentEnvironmentContext(session_factory=factory)
    context.configure(
        mode=OBSERVATION_MODE_ON_DEMAND,
        source_blueprint_path=EXECUTABLE,
    )
    host = ResidentApplicationHost(
        application_service=CanonicalApplicationRunService(),
        environment_context=context,
    )
    ingress = _ArmedIngress(required_paths=("ui.panel.open",))
    host.configure_learned_capability_verification(ingress=ingress)

    submission = host.submit(CanonicalApplicationRunRequest(
        project_path=EXECUTABLE,
        execution_mode="dry_run",
        requested_run_id="semantic.preflight.reject",
        skip_wait=True,
        max_steps=32,
        source_surface="semantic_observation_product_binding_test",
    ))
    assert submission.accepted is False
    assert submission.reason.startswith(HOST_HD12B_SEMANTIC_OBSERVATION_REQUIREMENT_UNSATISFIED)
    assert ingress.begin_calls == []
    assert factory.created == [], "declaration mismatch must reject before observation/capture materialization"
    assert host.health().active_run_id == ""
    host.shutdown()


def test_armed_verification_accepts_when_current_resident_semantic_source_declares_and_observes_required_path() -> None:
    providers = [
        _StaticProvider("mss_window_client", width=16, height=16, rgb=bytes((220, 60, 60)) * (16 * 16)),
        _StaticProvider("mss_window_client", width=16, height=16, rgb=bytes((220, 60, 60)) * (16 * 16)),
    ]
    target = _toy_window(width=16, height=16, title=PANEL_TITLE, hwnd=12003)
    service = _WindowService([target])
    authority = _bound_product_target(service, target)
    with patch(
        "automation_studio.capture_backend_product.create_explicit_mss_provider",
        side_effect=providers,
    ):
        context = ResidentEnvironmentContext(
            capture_window_service=service,
            window_target_lease_provider=authority.resolve_role_lease,
            window_target_lease_validator=authority.validate_runtime_lease,
            window_target_snapshot_provider=authority.snapshot,
        )
        context.configure(
            mode=OBSERVATION_MODE_ON_DEMAND,
            source_blueprint_path=PANEL_OBSERVATION,
        )
        host = ResidentApplicationHost(
            application_service=CanonicalApplicationRunService(),
            environment_context=context,
        )
        ingress = _ArmedIngress(required_paths=("ui.panel.open",))
        host.configure_learned_capability_verification(ingress=ingress)

        submission = host.submit(CanonicalApplicationRunRequest(
            project_path=EXECUTABLE,
            execution_mode="dry_run",
            requested_run_id="semantic.preflight.accept",
            skip_wait=True,
            max_steps=32,
            source_surface="semantic_observation_product_binding_test",
        ))
        assert submission.accepted is True
        assert ingress.completed.wait(timeout=4.0)
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline and host.health().active_run_id:
            time.sleep(0.005)
        assert len(ingress.begin_calls) == 1
        assert ingress.begin_calls[0]["pre_scene_state"]["ui"]["panel"]["open"] is False
        assert len(ingress.complete_calls) == 1
        assert ingress.complete_calls[0]["post_scene_state"]["ui"]["panel"]["open"] is False
        host.shutdown()


def test_semantic_observation_contract_inspector_has_no_runtime_capture_input_or_learning_authority() -> None:
    import ast

    source = ROOT / "automation_studio" / "semantic_observation_product_contract.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(str(node.module or ""))
    forbidden = (
        "runtime_plan.runner",
        "capture_backend_product",
        "approved_model_runtime_product",
        "input_service",
        "generic_input_product",
        "human_demonstration",
        "learning",
    )
    assert not any(fragment in module for module in imported for fragment in forbidden)


def test_armed_verification_rejects_before_run_when_declared_semantic_path_is_not_present_in_fresh_pre_scene() -> None:
    from tests.test_phase15e_resident_environment_observation_context import _FakeSessionFactory

    factory = _FakeSessionFactory()
    context = ResidentEnvironmentContext(session_factory=factory)
    context.configure(
        mode=OBSERVATION_MODE_ON_DEMAND,
        source_blueprint_path=PANEL_OBSERVATION,
    )
    host = ResidentApplicationHost(
        application_service=CanonicalApplicationRunService(),
        environment_context=context,
    )
    ingress = _ArmedIngress(required_paths=("ui.panel.open",))
    host.configure_learned_capability_verification(ingress=ingress)

    submission = host.submit(CanonicalApplicationRunRequest(
        project_path=EXECUTABLE,
        execution_mode="dry_run",
        requested_run_id="semantic.preflight.runtime-missing",
        skip_wait=True,
        max_steps=32,
        source_surface="semantic_observation_product_binding_test",
    ))
    assert submission.accepted is False
    assert "HOST_HD12B_PRE_SCENE_REQUIREMENT_UNOBSERVED:ui.panel.open" in submission.reason
    assert ingress.begin_calls == []
    assert len(factory.created) == 1
    assert factory.created[0].closed is True
    assert host.health().active_run_id == ""
    host.shutdown()


def test_armed_verification_rejects_before_observation_when_requirements_contract_is_not_positively_armed() -> None:
    from tests.test_phase15e_resident_environment_observation_context import _FakeSessionFactory

    class _InvalidRequirementsIngress(_ArmedIngress):
        def canonical_run_observation_requirements(self, source_blueprint_path):
            return {"armed": False, "required_scene_paths": [], "require_fresh": False}

    factory = _FakeSessionFactory()
    context = ResidentEnvironmentContext(session_factory=factory)
    context.configure(mode=OBSERVATION_MODE_ON_DEMAND, source_blueprint_path=PANEL_OBSERVATION)
    host = ResidentApplicationHost(
        application_service=CanonicalApplicationRunService(),
        environment_context=context,
    )
    ingress = _InvalidRequirementsIngress(required_paths=("ui.panel.open",))
    host.configure_learned_capability_verification(ingress=ingress)

    submission = host.submit(CanonicalApplicationRunRequest(
        project_path=EXECUTABLE,
        execution_mode="dry_run",
        requested_run_id="semantic.requirements.contract.invalid",
        skip_wait=True,
        max_steps=32,
        source_surface="semantic_observation_product_binding_test",
    ))
    assert submission.accepted is False
    assert submission.reason == (
        f"{HOST_HD12B_SEMANTIC_OBSERVATION_REQUIREMENT_UNSATISFIED}:requirements_contract_invalid"
    )
    assert factory.created == []
    assert ingress.begin_calls == []
    host.shutdown()


def test_detachable_shell_reuses_project_semantic_observation_by_default_with_explicit_advanced_override() -> None:
    source = (ROOT / "automation_studio" / "koyori_desktop_shell.py").read_text(encoding="utf-8")
    assert "ROLE_OBSERVATION_BLUEPRINT" in source
    assert "已沿用当前项目的观察配置和窗口" in source
    assert 'verification_observation_edit.setText(project_observation_path)' in source
    assert 'verification_observation_advanced_toggle = QPushButton(' in source
    assert '"高级 · 手动选择观察配置"' in source
    assert "选择只读观察蓝图" in source
    assert "配置只读观察" in source
    assert "读取场景状态" in source
    assert "koyori_hd_graduation_panel_semantic_observation.blueprint_v2.json" not in source
    assert "Koyori Human Demonstration Graduation Target" not in source
    assert "ui.panel.open" not in source


def test_semantic_observation_focused_bat_is_validator_only_and_cannot_submit_product_input() -> None:
    path = ROOT / "scripts" / "run_semantic_observation_product_binding_focused_keep_open.bat"
    source = path.read_text(encoding="utf-8")
    lowered = source.lower()
    assert "focused validator only" in lowered
    assert "tests\\test_semantic_observation_product_binding.py" in lowered
    assert "tests\\test_hd12b_resident_learned_capability_grounding_verification.py" in lowered
    assert "-m pytest" in lowered
    forbidden = (
        "approved_real_input",
        "operator_confirmed_real_input",
        "main.py run",
        "submit_saved_blueprint",
        "start_koyori.bat",
        "human_demonstration_learning_chapter_graduation_exam.py",
    )
    for token in forbidden:
        assert token not in lowered
