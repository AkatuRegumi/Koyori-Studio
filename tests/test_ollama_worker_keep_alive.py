"""Actual Worker stdin/HTTP contract, loopback fixture only; no model inference."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('model_id', ['fixture.readonly.a', 'fixture.readonly.b'])
@pytest.mark.parametrize('setting,expected', [(0, 0), (0.0, 0), ('0', '0'), ('2m', '2m'),
    (None, '5m'), ('', '5m')])
def test_explicit_zero_survives_actual_worker_json_http(model_id, setting, expected):
    from automation_studio.constrained_llm_goal_adapter_product_closure_p7b_v4331 import _candidate
    requests = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass
        def do_POST(self):
            assert self.path == '/api/chat'
            requests.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
            raw = json.dumps({'message': {'content': json.dumps(_candidate())},
                'done': True, 'done_reason': 'stop'}).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=.01), daemon=True)
    thread.start()
    envelope = {'schema': 'goal_model_provider_worker_request_v0_1', 'provider_id': 'fixture.local',
        'model_id': model_id, 'settings': {'api_base_url': f'http://127.0.0.1:{server.server_port}',
            'keep_alive': setting}, 'request': {'request_id': 'request.fixture', 'run_id': 'run.fixture',
            'user_goal_text': {'schema': 'user_goal_text_v0_1', 'text': 'Observe the test window', 'locale': 'en-US'},
            'timeout_ms': 4000, 'response_schema': {'schema_id': 'goal_model_candidate_v0_1',
                'candidate_count': 1, 'intent_allowlist': ['observe'], 'target_kind_allowlist': ['window'],
                'side_effect_allowlist': ['OBSERVE'], 'preferred_strategy_allowlist': ['known_binding', 'window_rebind']}}}
    try:
        result = subprocess.run([sys.executable, '-B', str(ROOT/'provider_workers/ollama_goal_model_worker.py')],
            input=json.dumps(envelope), capture_output=True, text=True, encoding='utf-8', timeout=6,
            env={**os.environ, 'PYTHONUTF8': '1', 'PYTHONDONTWRITEBYTECODE': '1'})
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)['ok'] is True
        assert len(requests) == 1 and requests[0]['model'] == model_id
        assert requests[0]['keep_alive'] == expected
        assert type(requests[0]['keep_alive']) is type(expected)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)
    assert not thread.is_alive()
