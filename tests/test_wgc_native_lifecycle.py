"""Opt-in real Windows capture, child-process isolated; never physical input."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

REGRESSION_META = {"tiers": ("focused",), "area": "capture_native", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}

pytestmark = pytest.mark.skipif(sys.platform != 'win32' or os.environ.get('KOYORI_WGC_NATIVE_TEST') != '1',
    reason='Requires explicit capture-only authorization and interactive Windows desktop')


@pytest.mark.parametrize('scenario', ['document', 'menu'])
@pytest.mark.parametrize('mode,samples', [('provider', 8), ('different', 4), ('callback-close', 1), ('destroyed', 1), ('resident', 3)])
def test_real_native_lifecycle_in_independent_process(tmp_path, scenario, mode, samples):
    output=tmp_path/'native-case'
    # Include the real windowless executable used by Resident. stdout/stderr
    # remain explicit pipes, not a product logging/monitoring system.
    executable=Path(sys.executable).with_name('pythonw.exe') if mode=='callback-close' else Path(sys.executable)
    command=[str(executable), '-B', '-m', 'tests.support.wgc_native_lifecycle_probe',
        '--output',str(output),'--scenario',scenario,'--mode',mode,'--samples',str(samples)]
    started=time.monotonic()
    p=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,encoding='utf-8',
        cwd=Path(__file__).resolve().parents[1],creationflags=subprocess.CREATE_NO_WINDOW)
    timed_out=False
    try:
        stdout,stderr=p.communicate(timeout=90)
    except subprocess.TimeoutExpired:
        timed_out=True
        # Kill only this test's own tree (including the venv launcher), never
        # a user Resident, target application, or any process found by name.
        subprocess.run(['taskkill','/PID',str(p.pid),'/T','/F'],capture_output=True,timeout=10)
        stdout,stderr=p.communicate(timeout=10)
    (tmp_path/'stdout.jsonl').write_text(stdout,encoding='utf-8')
    (tmp_path/'stderr.txt').write_text(stderr,encoding='utf-8')
    (tmp_path/'exit.json').write_text(json.dumps({'command':command,'exit_code':p.returncode,
        'timed_out':timed_out,'elapsed_seconds':time.monotonic()-started},indent=2),encoding='utf-8')
    assert not timed_out,stderr
    assert p.returncode==0,f'native exit={p.returncode}; {stderr}'
    events=[json.loads(line) for line in stdout.splitlines() if line.startswith('{')]
    assert events[-1]=={'stage':'complete','physical_input':False,'model_calls':0}
    if mode in {'provider','different'}:
        assert len([e for e in events if e['stage']=='provider.sampled'])==samples
        assert events[-2]['quiescent'] and events[-2]['control_wait_completed']
        assert events[-2]['process_mta_retained'] and events[-2]['wintypes_loaded']
    elif mode=='callback-close':
        assert any(e['stage']=='provider.callback-close' for e in events)
        assert events[-2]['quiescent'] and events[-2]['control_wait_completed']
        assert events[-2]['process_mta_retained'] and events[-2]['wintypes_loaded']
    elif mode=='destroyed':
        assert any(e['stage']=='provider.destroyed-rejected' for e in events)
    else:
        observed=[e for e in events if e['stage']=='resident.sampled']
        assert len(observed)==samples and all(e['health']['fresh_capture'] for e in observed)
        assert all(e['text'] for e in observed)
        assert all(e['expires_at_ms']-e['observed_at_ms']==1200 for e in observed)
