from __future__ import annotations

import inspect
import subprocess
import sys

from automation_studio.process_containment import (
    WINDOWS_CREATE_NO_WINDOW,
    hidden_worker_creationflags,
)
from automation_studio import (
    isolated_yolo_inference,
    persistent_yolo_inference,
    training_runner,
)


def test_hidden_worker_creationflags_is_windows_only_and_uses_create_no_window() -> None:
    flags = hidden_worker_creationflags()
    if sys.platform.startswith("win"):
        assert flags == int(
            getattr(subprocess, "CREATE_NO_WINDOW", WINDOWS_CREATE_NO_WINDOW)
        )
        assert flags == WINDOWS_CREATE_NO_WINDOW
    else:
        assert flags == 0


def test_all_training_env_python_workers_use_hidden_console_policy() -> None:
    persistent_source = inspect.getsource(
        persistent_yolo_inference.PersistentUltralyticsYOLOSession._start
    )
    isolated_source = inspect.getsource(
        isolated_yolo_inference.IsolatedUltralyticsYOLOAdapter.detect
    )
    training_source = inspect.getsource(
        training_runner.UltralyticsLocalTrainingBackend.run
    )

    assert "creationflags=hidden_worker_creationflags()" in persistent_source
    assert "creationflags=hidden_worker_creationflags()" in isolated_source
    assert "creationflags=hidden_worker_creationflags()" in training_source

    # Visibility policy must not discard worker diagnostics.
    assert "stdout=subprocess.PIPE" in persistent_source
    assert "stderr=subprocess.PIPE" in persistent_source
    assert "capture_output=True" in isolated_source
    assert "capture_output=True" in training_source
