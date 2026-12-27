from automation_studio.blueprint_v2 import BlueprintV2Project, BlueprintV2Node, BlueprintV2Edge, save_blueprint_v2
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.canonical_product_run_service import CanonicalProductRunRequest, run_canonical_product
from automation_studio.runtime_plan.runner import RuntimeInputResult


def test_shared_fail_node_preserves_actual_dispatch_rejection(tmp_path):
    path = tmp_path/'failure.json'
    save_blueprint_v2(BlueprintV2Project(name='causal input failure', entry_node='action',
        nodes=[BlueprintV2Node('action', 'input.key_press', params={'key': 'a'}),
               BlueprintV2Node('failed', 'core.fail', params={'reason': 'GENERIC_AUTHORED_MESSAGE'})],
        edges=[BlueprintV2Edge('reject', 'exec', 'action', 'failure', 'failed', 'exec_in')]), path)
    def rejected(*args):
        return RuntimeInputResult(False, 'EXACT_BACKEND_REFUSAL', {'ok': False,
            'backend': 'recording', 'dry_run': False, 'error': 'EXACT_BACKEND_REFUSAL',
            'metadata': {'input_issued': False}})
    result = run_canonical_product(CanonicalProductRunRequest(path),
        services=RuntimeServiceBundle(input_executor=rejected))
    assert not result.receipt.ok
    assert 'EXACT_BACKEND_REFUSAL' in result.receipt.error
    assert 'GENERIC_AUTHORED_MESSAGE' in result.receipt.error
    assert result.receipt.failure_provenance['cause_node_id'] == 'action'
    assert result.receipt.failure_provenance['cause_reason'] == 'EXACT_BACKEND_REFUSAL'


def test_explicit_fail_does_not_resurrect_handled_failure(tmp_path):
    path = tmp_path/'recovered.json'
    save_blueprint_v2(BlueprintV2Project(name='explicit user failure', entry_node='log',
        nodes=[BlueprintV2Node('log', 'core.log', params={'message': 'successful recovery'}),
               BlueprintV2Node('failed', 'core.fail', params={'reason': 'EXPLICIT_REASON'})],
        edges=[BlueprintV2Edge('next', 'exec', 'log', 'success', 'failed', 'exec_in')]), path)
    result = run_canonical_product(CanonicalProductRunRequest(path))
    assert result.receipt.error == 'EXPLICIT_REASON'
    assert not result.receipt.failure_provenance.get('cause_node_id')


def test_shared_fail_keeps_controller_reason_and_authored_context(tmp_path):
    path = tmp_path/'controller.json'
    save_blueprint_v2(BlueprintV2Project(name='generic controller refusal', entry_node='task',
        nodes=[BlueprintV2Node('task', 'controller.move_to_task', params={'controller_kind': 'move_to'}),
               BlueprintV2Node('failed', 'core.fail', params={'reason': 'GENERIC_CONTROLLER_FAILED'})],
        edges=[BlueprintV2Edge('reject', 'exec', 'task', 'failure', 'failed', 'exec_in')]), path)
    def refused(*a, **kw):
        return {'ok': False, 'outcome': 'failure', 'detail': 'controller refused',
            'controller_result': {'reason': 'FRESH_TARGET_CHANGED', 'real_input': False}}
    result = run_canonical_product(CanonicalProductRunRequest(path),
        services=RuntimeServiceBundle(controller_task_executor=refused))
    assert result.receipt.runner_started
    assert 'FRESH_TARGET_CHANGED' in result.receipt.error
    assert result.receipt.failure_provenance['cause_node_id'] == 'task'
    assert result.result.visited == ['task', 'failed']
