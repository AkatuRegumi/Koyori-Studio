"""Recorded-owner contract tests; no physical-input or AI semantic acceptance."""
from copy import deepcopy
from hashlib import sha256

import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.reviewed_learned_capability_admission import ReviewedLearnedCapabilityAdmissionService
from automation_studio.product_run_viewmodel import thaw_value


@pytest.fixture(autouse=True)
def isolated_product_roots(tmp_path, monkeypatch):
    monkeypatch.setenv('AUTOMATION_STUDIO_DATA_ROOT', str(tmp_path/'product_data'))
    monkeypatch.setenv('AUTOMATION_STUDIO_WINDOW_TARGET_ROOT', str(tmp_path/'window_profiles'))


class RecordedOwner:
    def __init__(self, receipt, verification):
        self.receipt, self.verification = deepcopy(receipt), deepcopy(verification)
    def revalidate_terminal_evidence(self, run_id, *, expected_receipt=None):
        if self.receipt is None or run_id != self.receipt['run_id']:
            raise ValueError('EXACT_OWNER_RUN_UNAVAILABLE')
        if expected_receipt is not None and expected_receipt != self.receipt:
            raise ValueError('EXACT_OWNER_RECEIPT_CHANGED')
        return deepcopy(self.receipt)
    def revalidate_postcondition_evidence(self, run_id, *, expected_verification):
        assert run_id == self.receipt['run_id']
        if expected_verification != self.verification:
            raise ValueError('EXACT_OWNER_VERIFICATION_CHANGED')
        return deepcopy(self.verification)


def source(tmp_path, *, live_recording_fixture=False):
    from test_v4_412_0_gtl6_source_neutral_learned_capability_reviewed_admission import _gt5_verified_blueprint, _record
    from automation_studio.guided_teaching_reviewed_learned_capability_dispatch import _guided_teaching_source
    path, result = _gt5_verified_blueprint(tmp_path)
    projected = _guided_teaching_source(_record(path, result))
    receipt = thaw_value(tuple(result['run']['receipt_summary']))
    verification = deepcopy(result['postcondition']['verification_result'])
    # The test Host represents a recorded live observation boundary only in the
    # positive admission contract case. Never label this Windows/live evidence.
    if live_recording_fixture:
        receipt['execution_settings'] = {'self_check': False, 'real_perception': True,
            'real_input': False, 'dry_run': True}
    owner = RecordedOwner(receipt, verification)
    args = dict(blueprint_path=str(path), blueprint_sha256='sha256:'+sha256(path.read_bytes()).hexdigest(),
        run_ref=receipt['run_id'], proposer={'kind': 'external_brain', 'identity': 'isolated.test', 'model_id': 'replaceable'},
        capability_id=load_blueprint_v2(path).project_capability_exports[0].capability_id,
        semantic_contract=projected['semantic_contract'], postcondition_verification=verification,
        evidence_owner=owner)
    return path, owner, args


def test_dry_proposal_is_durable_but_not_automatic_learning(tmp_path):
    path, owner, args = source(tmp_path/'source')
    library = LearnedBehaviorLibraryRepository(tmp_path/'library')
    service = ReviewedLearnedCapabilityAdmissionService(library_repository=library)
    before = path.read_bytes()
    candidate = service.propose_authored_candidate(**args)
    assert not candidate['review'] and library.load().state['revision'] == 0
    reopened = ReviewedLearnedCapabilityAdmissionService(library_repository=library)
    assert reopened.authored_candidate(candidate['candidate_id']) == candidate
    assert reopened.propose_authored_candidate(**args) == candidate
    with pytest.raises(ValueError, match='LIVE_VERIFICATION_REQUIRED|VERIFIED_EFFECT_REQUIRED'):
        reopened.approve_authored_candidate(candidate_id=candidate['candidate_id'],
            expected_candidate_hash=candidate['candidate_hash'], human_review_confirmed=True,
            review_ref='human:fixture', evidence_owner=owner)
    assert library.load().state['revision'] == 0 and path.read_bytes() == before


@pytest.mark.parametrize('case', ['cancel', 'cas', 'source', 'owner'])
def test_review_rejects_cancel_drift_and_missing_owner_without_membership(tmp_path, case):
    path, owner, args = source(tmp_path/'source')
    library = LearnedBehaviorLibraryRepository(tmp_path/'library')
    service = ReviewedLearnedCapabilityAdmissionService(library_repository=library)
    candidate = service.propose_authored_candidate(**args)
    before = service._authored_candidate_path(candidate['candidate_id']).read_bytes()
    if case == 'source': path.write_bytes(path.read_bytes()+b' ')
    if case == 'owner': owner.receipt = None
    with pytest.raises(ValueError):
        service.approve_authored_candidate(candidate_id=candidate['candidate_id'],
            expected_candidate_hash='sha256:wrong' if case == 'cas' else candidate['candidate_hash'],
            human_review_confirmed=case != 'cancel', review_ref='human:fixture', evidence_owner=owner)
    assert service._authored_candidate_path(candidate['candidate_id']).read_bytes() == before
    assert library.load().state['revision'] == 0


def test_recorded_verified_source_reuses_existing_admission_and_library_reload(tmp_path):
    path, owner, args = source(tmp_path/'source', live_recording_fixture=True)
    library = LearnedBehaviorLibraryRepository(tmp_path/'library')
    service = ReviewedLearnedCapabilityAdmissionService(library_repository=library, now_ms=lambda: 10000)
    candidate = service.propose_authored_candidate(**args)
    result = service.approve_authored_candidate(candidate_id=candidate['candidate_id'],
        expected_candidate_hash=candidate['candidate_hash'], human_review_confirmed=True,
        review_ref='human:recorded-fixture', evidence_owner=owner)
    assert result['learned_capability_admitted']
    loaded = LearnedBehaviorLibraryRepository(library.root).load()
    assert loaded.ok and len(loaded.state['entries']) == 1
    entry = loaded.state['entries'][0]
    saved = library.root / entry['relative_path']
    assert saved.read_bytes() == path.read_bytes()
    from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
    assert compile_saved_blueprint_product(saved).plan.entry_node
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunService, CanonicalApplicationRunRequest
    replay = CanonicalApplicationRunService().run(CanonicalApplicationRunRequest(
        project_path=saved, execution_mode='dry_run', max_steps=64))
    assert replay.receipt.ok and replay.receipt.unique_runner, replay.receipt.error
    assert replay.receipt.execution_settings['dry_run'] is True
    assert replay.receipt.execution_settings['real_input'] is False
    from automation_studio.learned_capability_manifest import load_learned_capability_manifest
    manifest = load_learned_capability_manifest(library.root / entry['manifest_relative_path'])
    assert manifest.provenance['source_kind'] == 'authored_saved_blueprint'
    assert manifest.provenance['proposer']['identity'] == 'isolated.test'
    assert manifest.provenance['review']['explicit_human_review'] is True
    service.approve_authored_candidate(candidate_id=candidate['candidate_id'],
        expected_candidate_hash=candidate['candidate_hash'], human_review_confirmed=True,
        review_ref='human:recorded-fixture', evidence_owner=owner)
    assert len(library.load().state['entries']) == 1


def test_verified_receipt_cannot_be_relabelled_as_different_effect(tmp_path):
    path, owner, args = source(tmp_path/'source', live_recording_fixture=True)
    args['semantic_contract']['verification']['expected'] = False
    service = ReviewedLearnedCapabilityAdmissionService(
        library_repository=LearnedBehaviorLibraryRepository(tmp_path/'library'))
    candidate = service.propose_authored_candidate(**args)
    with pytest.raises(ValueError, match='EFFECT_CONTRACT_MISMATCH'):
        service.approve_authored_candidate(candidate_id=candidate['candidate_id'],
            expected_candidate_hash=candidate['candidate_hash'], human_review_confirmed=True,
            review_ref='human:recorded-fixture', evidence_owner=owner)
    assert service._library.load().state['revision'] == 0


def test_formal_control_uses_existing_admission_owner_and_requires_review(tmp_path):
    from automation_studio.resident_local_control import (
        ResidentLocalControlServer, ResidentLocalControlClient,
        CONTROL_AUTHORED_SKILL_PROPOSE, CONTROL_AUTHORED_SKILL_CANDIDATE, CONTROL_AUTHORED_SKILL_APPROVE,
    )
    from types import SimpleNamespace
    path, owner, args = source(tmp_path/'source')
    service = ReviewedLearnedCapabilityAdmissionService(
        library_repository=LearnedBehaviorLibraryRepository(tmp_path/'library'))
    server = ResidentLocalControlServer(owner, SimpleNamespace(), state_dir=tmp_path/'control',
        request_process_stop=lambda reason: None, started_at_ms=1,
        reviewed_learned_capability_admission_service=service)
    server.start()
    try:
        client = ResidentLocalControlClient(tmp_path/'control')
        payload = {k: v for k, v in args.items() if k != 'evidence_owner'}
        result = client.request(CONTROL_AUTHORED_SKILL_PROPOSE, payload)
        assert result['ok'], result
        candidate = result['result']
        assert not candidate['review']
        loaded = client.request(CONTROL_AUTHORED_SKILL_CANDIDATE, {'candidate_id': candidate['candidate_id']})
        assert loaded['ok'] and loaded['result'] == candidate
        cancelled = client.request(CONTROL_AUTHORED_SKILL_APPROVE, {
            'candidate_id': candidate['candidate_id'], 'expected_candidate_hash': candidate['candidate_hash'],
            'human_review_confirmed': False, 'review_ref': 'not-confirmed'})
        assert not cancelled['ok']
        assert not service.authored_candidate(candidate['candidate_id'])['review']
        assert service._library.load().state['revision'] == 0
    finally:
        server.close()
