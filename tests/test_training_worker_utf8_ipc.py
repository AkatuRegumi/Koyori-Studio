"""Real stdio subprocesses, no Ultralytics imports, GPU work or real TrainingJob."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

from automation_studio.training_runner import (
    TrainingDatasetPolicy, TrainingDatasetSnapshot, TrainingJobSpec,
    TrainingRunnerError, UltralyticsLocalTrainingBackend,
)

REGRESSION_META = {"tiers": ("focused",), "area": "training_worker_ipc", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


# A disposable IPC peer at the existing worker path, not another product Worker.
# Deliberately use the same stdin text/JSON operation as the bundled Worker.
IPC_PEER = r'''
import hashlib, json, os, pathlib, sys, traceback
try:
    text = sys.stdin.read()
    request = json.loads(text)
    received = {"request": request, "stdin_encoding": sys.stdin.encoding,
        "wire_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
    result_path = pathlib.Path(request["result_json_path"])
    result_path.with_name("ipc_received.json").write_text(json.dumps(received, ensure_ascii=False), encoding="utf-8")
    print("训练输出 / 日本語の出力 / ü", flush=True)
    sys.stdout.buffer.write(b"native-stdout:\xfc\xff\n");sys.stdout.buffer.flush()
    sys.stderr.write("训练诊断 / 日本語の診断 / ü\n");sys.stderr.flush()
    sys.stderr.buffer.write(b"native-stderr:\xfc\xff\n");sys.stderr.buffer.flush()
    if __MODE__ == "failure":
        raise RuntimeError("真实异常保留 / 実際のエラー / ü")
    best = result_path.with_name("fixture-best.pt")
    best.write_bytes(b"IPC FIXTURE ONLY - NOT A TRAINED MODEL")
    payload = {"schema": "training_backend_result_v0_1", "ok": True,
        "best_model_path": str(best), "last_model_path": "", "metrics": {},
        "backend_metadata": {"fixture_only": True, "dataset_yaml": request["dataset_yaml"]}}
    if __PROTOCOL__ == "result_file":
        temporary = result_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, result_path)
    else:
        print("AUTOMATION_STUDIO_TRAINING_RESULT_JSON=" + json.dumps(payload, ensure_ascii=False), flush=True)
except Exception:
    traceback.print_exc(file=sys.stderr)
    sys.exit(23)
'''


def prepare(tmp_path, *, mode="success", protocol="result_file", unicode_paths=True):
    root = tmp_path / ("项目_日本語_ü" if unicode_paths else "repo")
    workers = root / "training_workers";workers.mkdir(parents=True)
    script = IPC_PEER.replace("__MODE__", repr(mode)).replace("__PROTOCOL__", repr(protocol))
    (workers / "ultralytics_yolo_train_worker.py").write_text(script, encoding="utf-8")
    snapshot_root = tmp_path / ("冻结_凍結_ü" if unicode_paths else "snapshot");snapshot_root.mkdir()
    yaml = snapshot_root / "data.yaml";yaml.write_text("train: images/train\nval: images/val\n", encoding="utf-8")
    snapshot = TrainingDatasetSnapshot(snapshot_id="snapshot.ipc_fixture", snapshot_hash="sha256:" + "1" * 64,
        root=snapshot_root, project_id="fixture.ipc", project_revision=1, project_hash="sha256:" + "2" * 64,
        frame_count=1, annotation_count=1, split_counts={"train": 1, "val": 0, "test": 0},
        class_counts={0: 1}, source_counts={"manual": 1}, excluded_annotation_count=0,
        exact_duplicate_group_count=0, policy=TrainingDatasetPolicy())
    job = tmp_path / ("任务_ジョブ_ü" if unicode_paths else "job");job.mkdir()
    spec = TrainingJobSpec(base_model=str(root / ("模型_モデル_ü.yaml" if unicode_paths else "müller.yaml")),
        device="cpu", workers=0, timeout_seconds=30)
    return UltralyticsLocalTrainingBackend(sys.executable, project_root=root), snapshot, spec, job


def force_legacy_default_and_capture(monkeypatch, codepage):
    # Emulate the codec selected by Popen on those Windows locales, without
    # changing the machine locale or the child's explicit UTF-8 environment.
    monkeypatch.setattr(subprocess, "_text_encoding", lambda: codepage)
    original = subprocess.run;calls = []
    def run(*args, **kwargs):
        calls.append(kwargs.copy())
        return original(*args, **kwargs)
    monkeypatch.setattr(subprocess, "run", run)
    return calls


def assert_wire_and_logs(backend, snapshot, spec, job, calls):
    assert len(calls) == 1
    received = json.loads((job / "ipc_received.json").read_text(encoding="utf-8"))
    request = received["request"]
    assert received["stdin_encoding"].lower().replace("_", "-") == "utf-8"
    assert received["wire_sha256"] == hashlib.sha256(calls[0]["input"].encode("utf-8")).hexdigest()
    assert calls[0]["encoding"] == "utf-8"
    assert request["dataset_yaml"] == str(snapshot.data_yaml)
    assert request["base_model"] == spec.base_model
    assert request["project"] == str(job / "backend_output")
    assert request["model_cache_dir"] == str((backend.project_root / "runs/training_model_cache").resolve())
    assert request["result_json_path"] == str(job / "backend_worker_result.json")
    for stream, text in (("stdout", "训练输出 / 日本語の出力 / ü"), ("stderr", "训练诊断 / 日本語の診断 / ü")):
        log = (job / f"backend_worker_{stream}.log").read_text(encoding="utf-8")
        assert text in log and r"\xfc\xff" in log and "\ufffd" not in log


@pytest.mark.parametrize("codepage", ["cp1252", "cp936", "cp932"])
@pytest.mark.parametrize("protocol", ["result_file", "stdout_marker"])
def test_real_worker_unicode_request_and_result_ignore_regional_default(tmp_path, monkeypatch, codepage, protocol):
    backend, snapshot, spec, job = prepare(tmp_path, protocol=protocol)
    calls = force_legacy_default_and_capture(monkeypatch, codepage)
    result = backend.run(snapshot=snapshot, spec=spec, job_dir=job)
    assert result.ok and result.best_model_path == job / "fixture-best.pt"
    assert result.backend_metadata["dataset_yaml"] == str(snapshot.data_yaml)
    assert "凍結" in str(snapshot.data_yaml) and "日本語" in str(backend.project_root)
    assert_wire_and_logs(backend, snapshot, spec, job, calls)


def test_cp1252_byte_fc_request_is_read_as_utf8_by_actual_child(tmp_path, monkeypatch):
    backend, snapshot, spec, job = prepare(tmp_path, unicode_paths=False)
    calls = force_legacy_default_and_capture(monkeypatch, "cp1252")
    result = backend.run(snapshot=snapshot, spec=spec, job_dir=job)
    assert result.ok and "müller.yaml" in calls[0]["input"]
    assert_wire_and_logs(backend, snapshot, spec, job, calls)


@pytest.mark.parametrize("codepage", ["cp1252", "cp936", "cp932"])
def test_nonzero_worker_exception_is_not_masked_by_diagnostic_decode(tmp_path, monkeypatch, codepage):
    backend, snapshot, spec, job = prepare(tmp_path, mode="failure")
    calls = force_legacy_default_and_capture(monkeypatch, codepage)
    with pytest.raises(TrainingRunnerError) as caught:
        backend.run(snapshot=snapshot, spec=spec, job_dir=job)
    assert caught.value.code == "TRAINING_BACKEND_FAILED"
    assert "RuntimeError: 真实异常保留 / 実際のエラー / ü" in caught.value.detail
    assert r"\xfc\xff" in caught.value.detail
    assert not (job / "backend_worker_result.json").exists() and not (job / "fixture-best.pt").exists()
    assert_wire_and_logs(backend, snapshot, spec, job, calls)
