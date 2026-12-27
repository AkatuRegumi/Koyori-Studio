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

DATA = {'alpha': 'A', 'beta': 'B', 'koyori': 'cat'}


def main() -> int:
    envelope = json.loads(sys.stdin.buffer.read().decode('utf-8'))
    if not isinstance(envelope, Mapping) or envelope.get('schema') != EXTERNAL_INTEGRATION_WORKER_REQUEST_SCHEMA:
        return 2
    authority = envelope.get('authority_scope', {})
    if not isinstance(authority, Mapping) or any(bool(value) for value in authority.values()):
        return 3
    operation = str(envelope.get('operation', '') or '')
    result = {
        'schema': EXTERNAL_INTEGRATION_WORKER_RESULT_SCHEMA,
        'ok': True,
        'provider_id': envelope['provider_id'],
        'adapter_id': envelope['adapter_id'],
        'request_id': envelope['request_id'],
        'operation': operation,
        'capabilities': [],
        'resources': [],
        'result': {},
        'protocol_metadata': {'fixture': 'lookup', 'transport': 'fixture-process'},
        'error_code': '',
        'detail': '',
    }
    if operation == EXTERNAL_OPERATION_DISCOVER:
        result['capabilities'] = [{
            'external_name': 'lookup.get',
            'display_name': 'Lookup value',
            'description': 'Independent deterministic fixture capability.',
            'input_schema': {
                'type': 'object',
                'properties': {'key': {'type': 'string'}},
                'required': ['key'],
                'additionalProperties': False,
            },
            'output_schema': {'type': 'object'},
            'annotations': {'fixture': True},
        }]
        result['resources'] = [{
            'uri': 'fixture://lookup/catalog',
            'name': 'Fixture catalog',
            'description': 'Read-only fixture resource proposal.',
            'mime_type': 'application/json',
            'annotations': {'fixture': True},
        }]
    elif operation == EXTERNAL_OPERATION_INVOKE:
        op = envelope.get('payload', {})
        if not isinstance(op, Mapping) or op.get('external_name') != 'lookup.get':
            result.update(ok=False, error_code='FIXTURE_CAPABILITY_UNKNOWN', detail='')
        else:
            args = op.get('arguments', {})
            key = str(args.get('key', '') or '') if isinstance(args, Mapping) else ''
            value = DATA.get(key)
            result['result'] = {
                'status': EXTERNAL_RESULT_SUCCEEDED,
                'content': [{'type': 'text', 'text': '' if value is None else value}],
                'structured_content': {'key': key, 'value': value, 'found': value is not None},
                'is_error': False,
                'error_code': '',
                'detail': '',
            }
    else:
        result.update(ok=False, error_code='FIXTURE_OPERATION_UNKNOWN', detail=operation)
    sys.stdout.write(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
