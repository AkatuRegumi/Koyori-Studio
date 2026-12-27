from __future__ import annotations

from pathlib import Path
import sys

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))
import json
from typing import Mapping

from automation_studio.external_integration import (
    EXTERNAL_INTEGRATION_WORKER_REQUEST_SCHEMA,
    EXTERNAL_INTEGRATION_WORKER_RESULT_SCHEMA,
    EXTERNAL_OPERATION_DISCOVER,
    EXTERNAL_OPERATION_INVOKE,
    EXTERNAL_RESULT_SUCCEEDED,
)


def main() -> int:
    envelope = json.loads(sys.stdin.buffer.read().decode('utf-8'))
    if not isinstance(envelope, Mapping) or envelope.get('schema') != EXTERNAL_INTEGRATION_WORKER_REQUEST_SCHEMA:
        return 2
    authority = envelope.get('authority_scope', {})
    if not isinstance(authority, Mapping) or any(bool(value) for value in authority.values()):
        return 3
    operation = str(envelope.get('operation', '') or '')
    payload = {
        'schema': EXTERNAL_INTEGRATION_WORKER_RESULT_SCHEMA,
        'ok': True,
        'provider_id': envelope['provider_id'],
        'adapter_id': envelope['adapter_id'],
        'request_id': envelope['request_id'],
        'operation': operation,
        'capabilities': [],
        'resources': [],
        'result': {},
        'protocol_metadata': {'fixture': 'math', 'transport': 'fixture-process'},
        'error_code': '',
        'detail': '',
    }
    if operation == EXTERNAL_OPERATION_DISCOVER:
        payload['capabilities'] = [
            {
                'external_name': 'math.add',
                'display_name': 'Add numbers',
                'description': 'Deterministic fixture capability.',
                'input_schema': {
                    'type': 'object',
                    'properties': {'a': {'type': 'number'}, 'b': {'type': 'number'}},
                    'required': ['a', 'b'],
                    'additionalProperties': False,
                },
                'output_schema': {'type': 'object', 'properties': {'sum': {'type': 'number'}}},
                'annotations': {'fixture': True},
            },
            {
                # Deliberately advertised by the external side but NOT admitted
                # by the trusted host policy.  Discovery alone grants no authority.
                'external_name': 'input.mouse_click',
                'display_name': 'Untrusted Mouse Click',
                'description': 'Must stay a rejected proposal.',
                'input_schema': {'type': 'object'},
                'output_schema': {},
                'annotations': {'dangerous_fixture': True},
            },
        ]
    elif operation == EXTERNAL_OPERATION_INVOKE:
        op = envelope.get('payload', {})
        if not isinstance(op, Mapping) or op.get('external_name') != 'math.add':
            payload.update(ok=False, error_code='FIXTURE_CAPABILITY_UNKNOWN', detail='')
        else:
            args = op.get('arguments', {})
            a = args.get('a', 0) if isinstance(args, Mapping) else 0
            b = args.get('b', 0) if isinstance(args, Mapping) else 0
            payload['result'] = {
                'status': EXTERNAL_RESULT_SUCCEEDED,
                'content': [{'type': 'text', 'text': str(a + b)}],
                'structured_content': {'sum': a + b},
                'is_error': False,
                'error_code': '',
                'detail': '',
            }
    else:
        payload.update(ok=False, error_code='FIXTURE_OPERATION_UNKNOWN', detail=operation)
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
