from __future__ import annotations

from pathlib import Path
import sys

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))
import json
import signal
import time
from typing import Mapping

from automation_studio.external_integration import EXTERNAL_INTEGRATION_WORKER_REQUEST_SCHEMA


def main() -> int:
    envelope = json.loads(sys.stdin.buffer.read().decode('utf-8'))
    if not isinstance(envelope, Mapping) or envelope.get('schema') != EXTERNAL_INTEGRATION_WORKER_REQUEST_SCHEMA:
        return 2
    # Long enough for the gate to kill this exact process externally.
    # On POSIX ignore SIGTERM so the host's hard-kill cleanup path is also covered.
    if hasattr(signal, 'SIGTERM'):
        try:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        except Exception:
            pass
    time.sleep(30.0)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
