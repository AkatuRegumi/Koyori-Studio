from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from automation_studio.guided_teaching_conversation_mode import (
    GuidedTeachingConversationModeService,
)
from automation_studio.guided_teaching_model_intent_proposal import (
    GuidedTeachingModelIntentProposalService,
)
from automation_studio.guided_teaching_turn_admission import (
    GuidedTeachingTurnAdmissionService,
)
from automation_studio.identity_memory_repository import default_identity_memory_root
from automation_studio.persona_profile import PersonaProfileStore
from automation_studio.resident_consultation import (
    RESIDENT_CONSULTATION_PROVIDER_REGISTRY_ENV,
)
from automation_studio.resident_conversational_activation import (
    CA1_MODEL_REGISTRY_ENV,
    KoyoriConversationActivationService,
    _bootstrap_product_identity,
    _load_local_model_registry,
)
from automation_studio.self_knowledge import SelfKnowledgeStore
from automation_studio.user_memory import UserMemoryStore


ROOT = Path(__file__).resolve().parents[1]


class _SharedModelHost:
    def __init__(self) -> None:
        self.proxy = SimpleNamespace()

    def resolve(self, provider_id: str, model_id: str):
        if (provider_id, model_id) == ("provider.shared", "model.shared"):
            return self.proxy
        return None

    def resource_identity(self, provider_id: str, model_id: str) -> dict:
        return {
            "schema": "goal_model_provider_resource_identity_v0_1",
            "provider_id": provider_id,
            "model_id": model_id,
            "registry_path": "C:/fixture/shared_registry.json",
            "provider_registered": self.resolve(provider_id, model_id) is not None,
            "provider_host_kind": "bounded_goal_model_provider_host",
            "provider_host_instance_ref": "bounded-goal-model-host:shared-fixture",
            "provider_host_owned": True,
            "process_local": True,
            "durable": False,
            "model_execution_authority": False,
            "runner_authority": False,
            "input_authority": False,
        }


class _Projection:
    def snapshot(self, *, session_id: str = "") -> dict:
        return {
            "available": True,
            "found": False,
            "session_id": "",
            "session_revision": 0,
            "stage": "NO_ACTIVE_SESSION",
            "classroom_state": "IDLE",
            "projection_hash": "sha256:tbs5",
            "next_step_options": [],
            "required_human_input": {},
        }


def _ca1(tmp_path: Path) -> tuple[KoyoriConversationActivationService, _SharedModelHost]:
    root = tmp_path / "identity"
    persona = PersonaProfileStore(root)
    self_store = SelfKnowledgeStore(root)
    user = UserMemoryStore(root)
    _bootstrap_product_identity(
        persona_store=persona,
        self_store=self_store,
        now_ms=1_000,
    )
    host = _SharedModelHost()
    service = KoyoriConversationActivationService(
        model_host=host,
        provider_id="provider.shared",
        model_id="model.shared",
        persona_store=persona,
        self_store=self_store,
        user_store=user,
        registry_path="C:/fixture/shared_registry.json",
    )
    return service, host


def test_tbs5_teaching_and_ca1_report_the_same_exact_host_owned_reasoning_resource(
    tmp_path: Path,
) -> None:
    ca1, host = _ca1(tmp_path)
    adapter = ca1.create_reasoning_adapter(timeout_ms=15_000)
    mt2 = GuidedTeachingModelIntentProposalService(model_reasoning_adapter=adapter)

    ca1_identity = ca1.health()["reasoning_resource"]
    teaching_identity = mt2.status()["reasoning_resource"]

    assert ca1_identity["provider_id"] == teaching_identity["provider_id"] == "provider.shared"
    assert ca1_identity["model_id"] == teaching_identity["model_id"] == "model.shared"
    assert (
        ca1_identity["registry_path"]
        == teaching_identity["registry_path"]
        == "C:/fixture/shared_registry.json"
    )
    assert (
        ca1_identity["provider_host_instance_ref"]
        == teaching_identity["provider_host_instance_ref"]
        == "bounded-goal-model-host:shared-fixture"
    )
    assert teaching_identity["adapter_reuses_provider_host"] is True
    assert teaching_identity["subsystem_model_override"] is False
    assert ca1_identity["shared_reasoning_resource_for_teaching"] is True
    assert ca1_identity["consultation_preference_applies"] is False
    assert mt2.status()["consultation_preference_applies"] is False


def test_tbs5_gtp3_status_exposes_configured_teaching_identity_before_any_model_call(
    tmp_path: Path,
) -> None:
    ca1, _host = _ca1(tmp_path)
    mt2 = GuidedTeachingModelIntentProposalService(
        model_reasoning_adapter=ca1.create_reasoning_adapter(timeout_ms=15_000)
    )
    projection = _Projection()
    turns = GuidedTeachingTurnAdmissionService(projection_service=projection)  # type: ignore[arg-type]
    conversation = GuidedTeachingConversationModeService(
        projection_service=projection,  # type: ignore[arg-type]
        turn_admission_service=turns,
        model_intent_proposal_service=mt2,
    )

    status = conversation.status()
    identity = status["teaching_reasoning_resource"]
    assert status["teaching_reasoning_resource_visible"] is True
    assert status["last_model_call"]["outcome"] == "NO_TEACHING_MODEL_CALL_YET"
    assert identity["provider_id"] == "provider.shared"
    assert identity["model_id"] == "model.shared"
    assert identity["registry_path"] == "C:/fixture/shared_registry.json"
    assert identity["provider_host_instance_ref"] == "bounded-goal-model-host:shared-fixture"
    assert status["consultation_preference_applies"] is False
    assert status["consultation_model_selector_applies"] is False
    assert status["subsystem_model_override"] is False


def test_tbs5_default_ca1_registry_identity_remains_current_local_qwen_without_model_switch() -> None:
    host, provider_id, model_id, registry_path = _load_local_model_registry(ROOT)
    identity = host.resource_identity(provider_id, model_id)

    assert provider_id == "provider.ollama.local"
    assert model_id == "qwen2.5:7b-instruct"
    assert Path(registry_path).name == "phase11c_live_local_qwen_goal_model_provider_registry.json"
    assert Path(identity["registry_path"]).name == Path(registry_path).name
    assert identity["provider_registered"] is True
    assert identity["provider_host_owned"] is True
    assert identity["provider_host_instance_ref"].startswith("bounded-goal-model-host:")


def test_tbs5_consultation_model_selection_is_a_separate_surface_not_teaching_profile() -> None:
    consultation_payload = json.loads(
        (ROOT / "config" / "resident_consultation_provider_registry.json").read_text(
            encoding="utf-8"
        )
    )
    assert consultation_payload["default"]["model_id"] == "gemma3:12b"
    assert CA1_MODEL_REGISTRY_ENV != RESIDENT_CONSULTATION_PROVIDER_REGISTRY_ENV

    source = (
        ROOT / "automation_studio" / "resident_conversation_window.py"
    ).read_text(encoding="utf-8")
    assert 'consultation_mode = QCheckBox("看屏幕 / 指定模型"' in source
    assert "_set_consultation_widgets_visible(enabled)" in source
    assert "if enabled and consultation_mode.isChecked():" in source
    assert "consultation_mode.setChecked(False)" in source
    assert "仅这一模式显示 Provider / 模型选择" in source


def test_tbs5_resident_health_projects_alignment_diagnostics_without_new_authority() -> None:
    source = (
        ROOT / "automation_studio" / "resident_product_process.py"
    ).read_text(encoding="utf-8")
    assert '"reasoning_resource_alignment": reasoning_resource_alignment' in source
    assert '"same_provider_host_instance": same_host_instance' in source
    assert '"same_provider_model": same_provider_model' in source
    assert '"same_registry": same_registry' in source
    assert '"teaching_reuses_ca1_host_owned_resource"' in source
    assert '"consultation_preference_applies_to_teaching": False' in source
    assert '"diagnostics_only": True' in source
    assert '"execution_authority": False' in source
    assert '"runner_authority": False' in source
    assert '"input_authority": False' in source


def test_tbs5_future_stronger_brain_direction_is_one_shared_profile_not_subsystem_hardcoding(
    tmp_path: Path,
) -> None:
    ca1, _host = _ca1(tmp_path)
    ca1_identity = ca1.reasoning_resource_identity()
    mt2 = GuidedTeachingModelIntentProposalService(
        model_reasoning_adapter=ca1.create_reasoning_adapter()
    )
    teaching_status = mt2.status()

    assert ca1_identity["future_shared_resident_reasoning_profile_recommended"] is True
    assert ca1_identity["per_subsystem_model_hardcoding_recommended"] is False
    assert teaching_status["future_shared_resident_reasoning_profile_recommended"] is True
    assert teaching_status["per_subsystem_model_hardcoding_recommended"] is False
