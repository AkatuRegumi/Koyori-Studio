from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from automation_studio import human_demonstration_learned_capability_saved_blueprint_reuse_closure as hd11d
from automation_studio import human_demonstration_learned_capability_canonical_product_reuse_closure as hd11e
from automation_studio.cognition_candidate_final_admission import CognitionCandidateApplicabilityContext
from automation_studio.cognition_semantic_composition_activation import CognitionSemanticCompositionActivation
from automation_studio.cognition_semantic_composition_final_admission import CognitionSemanticCompositionFinalAdmissionBridge
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.learned_capability_semantic_index import LearnedCapabilitySemanticIndexRepository
from automation_studio.nodes.builtin import default_registry
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_local_control import (
    CONTROL_COGNITION_SEMANTIC_COMPOSITION,
    CONTROL_COGNITION_SEMANTIC_COMPOSITION_ADMIT,
    CONTROL_SUBMIT_SAVED_BLUEPRINT,
    ResidentLocalControlServer,
)
from automation_studio.resident_request_inbox import ResidentRequestInbox
from tests.test_hd11a_human_demonstration_learned_capability_library_ingestion import ROOT, _residual_hd10e
from tests.test_hd11d_human_demonstration_learned_capability_saved_blueprint_reuse_closure import (
    _chain_from_hd10e,
    _context,
    _exec_only_approved_hd10e,
    _scene,
)


def _ordinary_stack(library_root: Path):
    library = LearnedBehaviorLibraryRepository(library_root)
    registry = LearnedCapabilityRegistryRepository(library_root, library_repository=library)
    semantic = LearnedCapabilitySemanticIndexRepository(library_root, registry_repository=registry)
    activation = CognitionSemanticCompositionActivation(semantic_index=semantic)
    final = CognitionSemanticCompositionFinalAdmissionBridge(
        cognition_activation=activation,
        registry_repository=registry,
        semantic_index=semantic,
        node_registry=default_registry(),
    )
    return activation, final


def _hd11d_from_hd10e(source: dict, artifact_root: Path, library_root: Path) -> dict:
    hd11c_source = _chain_from_hd10e(source, artifact_root, library_root)
    return hd11d.project_human_demonstration_learned_capability_saved_blueprint_reuse_closure(
        [hd11c_source], library_root=library_root
    )


def _wait_terminal(host: ResidentApplicationHost, run_id: str, timeout_s: float = 8.0):
    deadline = time.monotonic() + timeout_s
    last = None
    while time.monotonic() < deadline:
        last = host.snapshot(run_id)
        if last is not None and last.terminal:
            return last
        time.sleep(0.01)
    raise AssertionError(f"run did not become terminal: {last!r}")


def _wait_host_idle(host: ResidentApplicationHost, timeout_s: float = 3.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not str(host.health().active_run_id or ""):
            return
        time.sleep(0.01)
    raise AssertionError(f"Resident host did not return idle: {host.health().to_dict()!r}")


def _rehash(payload: dict) -> dict:
    cloned = deepcopy(payload)
    cloned.pop("projection_hash", None)
    encoded = json.dumps(
        cloned, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    cloned["projection_hash"] = "sha256:" + sha256(encoded).hexdigest()
    return cloned


def test_hd11e_projection_preserves_hd11d_lineage_and_declares_only_existing_canonical_product_surface(tmp_path: Path) -> None:
    admitted, artifacts = _exec_only_approved_hd10e(tmp_path / "chain")
    library_root = tmp_path / "library"
    source = _hd11d_from_hd10e(admitted, artifacts, library_root)
    projection = hd11e.project_human_demonstration_learned_capability_canonical_product_reuse_closure(
        [source], library_root=library_root
    )
    hd11e.validate_human_demonstration_learned_capability_canonical_product_reuse_closure(projection)
    assert projection["canonical_product_reuse_record_count"] == 1
    assert projection["normal_saved_blueprint_submission_candidate_count"] == 1
    assert projection["existing_resident_submit_saved_blueprint_surface_reused"] is True
    assert projection["existing_resident_request_inbox_reused"] is True
    assert projection["existing_resident_application_host_reused"] is True
    assert projection["existing_canonical_application_run_service_reused"] is True
    assert projection["existing_standard_compiler_required"] is True
    assert projection["existing_unique_runner_required"] is True
    assert projection["product_submission_performed_by_projection"] is False
    assert projection["runner_invoked_by_projection"] is False


def test_hd11e_full_learned_capability_fresh_goal_materializes_then_runs_through_normal_resident_canonical_path(tmp_path: Path) -> None:
    # First produce one real learned capability through the complete HD10/HD11 knowledge path.
    admitted, artifacts = _exec_only_approved_hd10e(tmp_path / "chain")
    library_root = tmp_path / "library"
    hd11d_source = _hd11d_from_hd10e(admitted, artifacts, library_root)
    projection = hd11e.project_human_demonstration_learned_capability_canonical_product_reuse_closure(
        [hd11d_source], library_root=library_root
    )
    assert projection["normal_saved_blueprint_submission_candidate_count"] == 1

    # Drop all HD pipeline objects.  Re-open only ordinary product repositories and normal Resident surfaces.
    activation, final = _ordinary_stack(library_root)
    real_host = ResidentApplicationHost(journal_path=tmp_path / "resident_journal.json")
    inbox = ResidentRequestInbox(real_host, registry=default_registry(), project_root=ROOT)

    class _Observed:
        def __init__(self, scene_state):
            self.ok = True
            self.reason = "OK"
            self.scene_state = scene_state

    class _CognitionHostFacade:
        """Fresh SceneState shim only; product submission remains owned by real_host/inbox."""

        def __init__(self, product_host: ResidentApplicationHost):
            self._product_host = product_host
            self.observe_count = 0

        def observe_environment_fresh_once(self):
            self.observe_count += 1
            return _Observed(_scene(self.observe_count))

        def current_cognition_applicability_context(self):
            return CognitionCandidateApplicabilityContext(
                goal_id="goal.hd11e.fresh",
                environment_contract_id="env.test.panel",
                learning_scope_id="scope.test",
                source_run_id="run.hd11e.prior_context",
            )

        def health(self):
            return self._product_host.health()

        def snapshot(self, run_id: str):
            return self._product_host.snapshot(run_id)

        def command(self, run_id: str, command: str, *, reason: str = ""):
            return self._product_host.command(run_id, command, reason=reason)

    facade = _CognitionHostFacade(real_host)
    server = ResidentLocalControlServer(
        facade,  # type: ignore[arg-type]
        inbox,
        state_dir=tmp_path / "resident_control",
        request_process_stop=lambda reason: None,
        started_at_ms=1,
        now_ms=lambda: 2000,
        cognition_semantic_composition_activation=activation,
        cognition_semantic_composition_final_admission=final,
    )
    try:
        proposed = server._dispatch(
            CONTROL_COGNITION_SEMANTIC_COMPOSITION,
            {
                "goal_ref": "goal.hd11e.fresh",
                "goal_predicate": {
                    "kind": "scene_state_predicate",
                    "scene_path": "ui.panel.open",
                    "operator": "eq",
                    "expected": True,
                    "require_fresh": True,
                },
                "goal_intent": "open_panel",
                "composition_family": "ui_interaction",
                "side_effect_policy": "OBSERVE",
                "root_request_id": "request.hd11e.fresh",
            },
        )
        assert proposed["activated"] is True, proposed
        assert proposed["proposal"]["steps"][0]["capability_id"] == "capability.local_counter"

        admitted_payload = server._dispatch(CONTROL_COGNITION_SEMANTIC_COMPOSITION_ADMIT, {})
        assert facade.observe_count == 2
        assert admitted_payload["ok"] is True
        assert admitted_payload["admitted"] is True
        assert admitted_payload["materialized"] is True
        assert admitted_payload["next_product_operation"] == CONTROL_SUBMIT_SAVED_BLUEPRINT
        saved = Path(admitted_payload["materialization"]["saved_blueprint_path"]).resolve(strict=False)
        assert saved.is_file()

        submission = server._dispatch(
            CONTROL_SUBMIT_SAVED_BLUEPRINT,
            {
                "project_path": str(saved),
                "request_id": "request.hd11e.product",
                "run": {
                    "execution_mode": "dry_run",
                    "skip_wait": True,
                    "max_steps": 64,
                    "requested_run_id": "run.hd11e.product",
                    "source_surface": "resident_normal_saved_blueprint_product_reuse",
                },
            },
        )
        assert submission["accepted"] is True
        assert submission["run_id"] == "run.hd11e.product"
        assert submission["queued"] is False
        assert submission["runtime_plan_persisted"] is False
        assert submission["direct_input_authority"] is False

        terminal = _wait_terminal(real_host, "run.hd11e.product")
        assert terminal.lifecycle_state == "SUCCEEDED"
        assert Path(terminal.source_blueprint_path).resolve(strict=False) == saved
        receipt = dict(terminal.receipt_summary)
        assert receipt["ok"] is True
        assert receipt["runner_started"] is True
        assert receipt["identity_match"] is True
        assert receipt["standard_compiler"] is True
        assert receipt["unique_runner"] is True
        assert receipt["second_runner"] is False
        assert Path(str(receipt["source_blueprint_path"])).resolve(strict=False) == saved
        result = dict(terminal.result_summary)
        assert result["ok"] is True
        safety = real_host.health().canonical_safety
        assert safety["unique_runner"] is True
        assert safety["second_runner"] is False
        _wait_host_idle(real_host)
    finally:
        real_host.shutdown()


def test_hd11e_residual_lineage_stays_residual_and_fabricates_no_product_run(tmp_path: Path) -> None:
    source, artifacts = _residual_hd10e(tmp_path / "residual")
    library_root = tmp_path / "library"
    hd11d_source = _hd11d_from_hd10e(source, artifacts, library_root)
    projection = hd11e.project_human_demonstration_learned_capability_canonical_product_reuse_closure(
        [hd11d_source], library_root=library_root
    )
    assert projection["canonical_product_reuse_record_count"] == 0
    assert projection["canonical_product_reuse_residual_count"] == 1
    residual = projection["canonical_product_reuse_residuals"][0]
    assert residual["saved_blueprint_fabricated"] is False
    assert residual["product_run_fabricated"] is False


def test_hd11e_semantic_revision_drift_requires_fresh_hd11d(tmp_path: Path) -> None:
    admitted, artifacts = _exec_only_approved_hd10e(tmp_path / "chain")
    library_root = tmp_path / "library"
    source = _hd11d_from_hd10e(admitted, artifacts, library_root)
    stale = deepcopy(source)
    stale["semantic_index_revision"] = "sha256:" + "0" * 64
    stale = _rehash(stale)
    with pytest.raises(hd11e.HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError):
        hd11e.project_human_demonstration_learned_capability_canonical_product_reuse_closure(
            [stale], library_root=library_root
        )


def test_hd11e_projection_tamper_is_detected(tmp_path: Path) -> None:
    admitted, artifacts = _exec_only_approved_hd10e(tmp_path / "chain")
    library_root = tmp_path / "library"
    projection = hd11e.project_human_demonstration_learned_capability_canonical_product_reuse_closure(
        [_hd11d_from_hd10e(admitted, artifacts, library_root)], library_root=library_root
    )
    tampered = deepcopy(projection)
    tampered["runner_invoked_by_projection"] = True
    with pytest.raises(hd11e.HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError):
        hd11e.validate_human_demonstration_learned_capability_canonical_product_reuse_closure(tampered)


def test_hd11e_is_validation_only_and_product_runtime_does_not_depend_on_hd11e() -> None:
    module = (
        ROOT / "automation_studio" / "human_demonstration_learned_capability_canonical_product_reuse_closure.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(module)
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")
    assert not any(name.startswith("automation_studio.resident_local_control") for name in imported)
    assert not any(name.startswith("automation_studio.resident_application_host") for name in imported)
    assert not any(name.startswith("automation_studio.canonical_application_run_service") for name in imported)
    assert not any(name.startswith("automation_studio.runtime_plan.runner") for name in imported)
    for path in (
        ROOT / "automation_studio" / "resident_local_control.py",
        ROOT / "automation_studio" / "resident_request_inbox.py",
        ROOT / "automation_studio" / "resident_application_host.py",
        ROOT / "automation_studio" / "canonical_application_run_service.py",
        ROOT / "automation_studio" / "canonical_product_run_service.py",
    ):
        assert "human_demonstration_learned_capability_canonical_product_reuse_closure" not in path.read_text(
            encoding="utf-8"
        )


def test_hd11e_direct_script_entry_bootstraps_project_root_and_help_works() -> None:
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    completed = subprocess.run(
        [
            sys.executable,
            "tools/hd11e_human_demonstration_learned_capability_canonical_product_reuse_closure.py",
            "--help",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "submit_saved_blueprint" in completed.stdout
    assert "unique Runner" in completed.stdout
