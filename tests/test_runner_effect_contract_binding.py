"""Real canonical execution with recording I/O; never physical-input evidence."""
from copy import deepcopy

import pytest

from automation_studio.action_effect_verification import causal_verdict_matches
from automation_studio.blueprint_v2 import BlueprintV2Project, BlueprintV2Node, BlueprintV2Edge, save_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService, CanonicalApplicationRunRequest
from automation_studio.scene_state_postcondition_verification import normalize_scene_state_postcondition_contract
from tests.ic5_fixtures import with_effect_boundary, effect_services


@pytest.mark.parametrize('path,expected', [('ui.demo.confirmed', True), ('measurements.level', 0.75)])
@pytest.mark.parametrize('kind', ['scene_path_equals', 'scene_path_not_equals'])
def test_runner_proof_binds_the_exact_canonical_effect_contract(tmp_path, path, expected, kind):
    verification = {'scene_path': path, 'operator': 'eq', 'expected': expected, 'require_fresh': True}
    p = BlueprintV2Project(name='generic effect contract', entry_node='start',
        nodes=[BlueprintV2Node('start', 'core.start'),
               BlueprintV2Node('action', 'input.key_press', params={'key': 'a'}),
               BlueprintV2Node('done', 'core.log', params={'message': 'verified'})],
        edges=[BlueprintV2Edge('e0', 'exec', 'start', 'success', 'action', 'exec_in'),
               BlueprintV2Edge('e1', 'exec', 'action', 'success', 'done', 'exec_in')],
        meta={'self_authoring_environment_contract': {'verification': verification}})
    with_effect_boundary(p)
    requested = deepcopy(verification)
    if kind == 'scene_path_not_equals':
        requested.update(operator='ne', expected=not expected if isinstance(expected, bool) else 0.0)
        verifier = next(n for n in p.nodes if n.id == 'ic5_verify')
        verifier.params.update(effect_kind=kind, expected_value=requested['expected'])
    source = tmp_path/'effect.blueprint_v2.json'
    save_blueprint_v2(p, source)
    app = CanonicalApplicationRunService()
    result = app.run(CanonicalApplicationRunRequest(project_path=source, max_steps=20),
                     services=effect_services(project=p))
    assert result.receipt.ok, result.receipt.error
    receipt = app.revalidate_terminal_evidence(result.receipt.run_id)
    proof = receipt['semantic_verification']['causal_verification']
    contract = normalize_scene_state_postcondition_contract(requested)
    assert causal_verdict_matches(proof, run_id=receipt['run_id'],
        action_id=proof['action_id'], effect_contract=contract)
    for changed in [{'scene_path': 'ui.another_effect'}, {'expected': not requested['expected']}]:
        altered = {**contract, **changed}
        assert not causal_verdict_matches(proof, run_id=receipt['run_id'],
            action_id=proof['action_id'], effect_contract=altered)
    unbound = deepcopy(proof)
    unbound.pop('effect_contract_hash', None)
    assert not causal_verdict_matches(unbound, run_id=receipt['run_id'],
        action_id=proof['action_id'], effect_contract=contract)
