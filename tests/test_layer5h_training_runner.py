from __future__ import annotations

import io
from pathlib import Path

from PIL import Image
import pytest

from automation_studio.layer5h_training_runner_gate import run_gate
from automation_studio.training_dataset_project import AnnotationProjectStore
from automation_studio.training_runner import (
    TrainingDatasetSnapshotBuilder,
    TrainingRunnerError,
    verify_training_snapshot,
    training_runner_authority_facts,
)


def _png() -> bytes:
    image = Image.new("RGB", (120, 80), (20, 30, 40))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_training_snapshot_rejects_unconfirmed_annotation(tmp_path: Path) -> None:
    root = tmp_path / "project"
    store = AnnotationProjectStore(root)
    store.create(project_id="p", display_name="p", classes=["target"])
    frame = store.import_detached_frame(_png(), suffix=".png", expected_revision=0).frame
    store.add_annotation(
        frame_id=frame.frame_id,
        class_id=0,
        bbox={"x": 10, "y": 10, "width": 20, "height": 20},
        review_status="needs_review",
        expected_revision=1,
    )
    with pytest.raises(TrainingRunnerError) as error:
        TrainingDatasetSnapshotBuilder(root).build(tmp_path / "snapshot")
    assert error.value.code == "TRAINING_SNAPSHOT_UNCONFIRMED_ANNOTATION"


def test_training_snapshot_rejects_unresolved_hard_sample(tmp_path: Path) -> None:
    root = tmp_path / "project"
    store = AnnotationProjectStore(root)
    store.create(project_id="p", display_name="p", classes=["target"])
    frame = store.import_detached_frame(_png(), suffix=".png", expected_revision=0).frame
    annotation = store.add_annotation(
        frame_id=frame.frame_id,
        class_id=0,
        bbox={"x": 10, "y": 10, "width": 20, "height": 20},
        expected_revision=1,
    )
    store.add_hard_sample(
        frame_id=frame.frame_id,
        reason="needs_review",
        annotation_ids=[annotation.annotation_id],
        expected_revision=2,
    )
    with pytest.raises(TrainingRunnerError) as error:
        TrainingDatasetSnapshotBuilder(root).build(tmp_path / "snapshot")
    assert error.value.code == "TRAINING_SNAPSHOT_UNRESOLVED_HARD_SAMPLES"


def test_training_runner_authority_has_no_runtime_control() -> None:
    facts = training_runner_authority_facts()
    assert facts["training_sidecar"] is True
    assert facts["runner_authority"] is False
    assert facts["runtime_plan_authority"] is False
    assert facts["input_authority"] is False
    assert facts["capture_session_authority"] is False
    assert facts["runtime_model_approval_authority"] is False
    assert facts["automatic_model_promotion"] is False


def test_layer5h_zero_to_training_gate(tmp_path: Path) -> None:
    report = run_gate(tmp_path / "gate")
    assert report["ok"] is True
    assert all(report["checks"].values())


def test_training_snapshot_file_corruption_fails_closed(tmp_path: Path) -> None:
    from automation_studio.layer5g_synthetic_dataset_composer_gate import run_gate as run_layer5g_gate
    upstream = run_layer5g_gate(tmp_path / "upstream")
    root = Path(upstream["details"]["project_root"])
    snapshot = TrainingDatasetSnapshotBuilder(root).build(tmp_path / "snapshot")
    image = next((snapshot.root / "images").rglob("*.*"))
    image.write_bytes(b"corrupt")
    with pytest.raises(TrainingRunnerError) as error:
        verify_training_snapshot(snapshot)
    assert error.value.code == "TRAINING_SNAPSHOT_FILE_HASH_MISMATCH"



def test_training_snapshot_data_yaml_anchors_relative_splits_to_yaml_parent(tmp_path: Path) -> None:
    from automation_studio.layer5g_synthetic_dataset_composer_gate import run_gate as run_layer5g_gate

    upstream = run_layer5g_gate(tmp_path / "upstream_yaml")
    project_root = Path(upstream["details"]["project_root"])
    snapshot = TrainingDatasetSnapshotBuilder(project_root).build(tmp_path / "snapshot_yaml")
    yaml = snapshot.data_yaml.read_text(encoding="utf-8")

    # Ultralytics resolves an omitted dataset root from the data.yaml parent.
    # A literal `path: .` is instead resolved from the worker CWD and breaks
    # relocatable snapshots when training is launched from the repository root.
    assert "path:" not in yaml
    for relative in ("images/train", "images/val", "images/test"):
        assert relative in yaml
        assert (snapshot.data_yaml.parent / relative).is_dir()


def test_layer5h_training_environment_scripts_pin_cuda_torch_and_fail_closed_on_cpu_only() -> None:
    root = Path(__file__).resolve().parents[1]
    setup = (root / "scripts" / "setup_layer5h_ultralytics_training_env_keep_open.bat").read_text(encoding="utf-8")
    check = (root / "scripts" / "check_layer5h_real_training_environment_keep_open.bat").read_text(encoding="utf-8")
    repair = (root / "scripts" / "repair_layer5h_polars_training_dependency_keep_open.bat").read_text(encoding="utf-8")

    assert "https://download.pytorch.org/whl/cu126" in setup
    assert '"torch==2.13.0" "torchvision==0.28.0"' in setup
    assert "pip uninstall -y torch torchvision torchaudio" in setup
    assert "torch.cuda.is_available()" in setup
    assert "NVIDIA was detected, but the installed PyTorch build cannot access CUDA" in setup
    assert "POLARS_VERSION=1.42.1" in setup
    assert "polars==%POLARS_VERSION%" in setup
    assert "pip check" in setup
    assert "polars as pl" in setup

    assert "torch_cuda_runtime" in check
    assert "polars as pl" in check
    assert "platform_machine" in check
    assert "PROCESSOR_ARCHITECTURE" in check
    assert "torch.cuda.is_available()" in check
    assert "device=0 and is NOT GPU-ready yet" in check
    assert "[OK] Real local Ultralytics training environment is GPU-ready." in check
    assert "POLARS_VERSION=1.42.1" in repair
    assert "pip uninstall -y polars polars-runtime-32" in repair
    assert "Torch/CUDA packages are not reinstalled." in repair


def test_real_training_smoke_pins_offline_safe_ultralytics_controls() -> None:
    from automation_studio.training_runner import TrainingJobSpec

    spec = TrainingJobSpec()
    payload = spec.to_dict()
    assert payload["amp"] is False
    assert payload["compile_model"] is False
    assert payload["pretrained"] is False

    root = Path(__file__).resolve().parents[1]
    worker = (root / "training_workers" / "ultralytics_yolo_train_worker.py").read_text(encoding="utf-8")
    cli = (root / "automation_studio" / "layer5h_real_ultralytics_training.py").read_text(encoding="utf-8")
    bat = (root / "scripts" / "run_layer5h_real_ultralytics_training_keep_open.bat").read_text(encoding="utf-8")

    assert '"amp": bool(request.get("amp", False))' in worker
    assert '"compile": bool(request.get("compile", False))' in worker
    assert '"pretrained": bool(request.get("pretrained", False))' in worker
    assert "_normalize_model_spec" in worker
    assert "GITHUB_ASSETS_NAMES" in worker
    assert "attempt_download_asset" in worker
    assert "pretrained_asset_resolve_started" in worker
    assert "pretrained_asset_resolve_completed" in worker
    assert "TRAINING_PRETRAINED_ASSET_NOT_FOUND" in worker
    assert "traceback.print_exc(file=sys.stderr)" in worker
    assert "import polars as pl" in worker
    assert "polars_version" in worker
    assert "platform_probe" in worker
    assert "TRAINING_WORKER_WINDOWS_MACHINE_UNRESOLVED" in worker
    assert "[TRAINING_WORKER_PHASE]" in worker
    assert "AUTOMATION_STUDIO_TRAINING_RESULT_JSON=" in worker
    assert 'request.get("result_json_path"' in worker
    assert 'os.replace(result_tmp_path, result_json_path)' in worker
    assert 'result_committed' in worker
    assert 'sys.stdout.write("\\n" + RESULT_MARKER' in worker
    assert 'parser.add_argument("--workers", type=int, default=0)' in cli
    assert "--workers 0" in bat


def test_ultralytics_backend_protocol_ignores_noisy_stdout_and_persists_worker_logs(tmp_path: Path, monkeypatch) -> None:
    import json
    import subprocess
    import sys

    from automation_studio.training_runner import (
        TrainingBackendResult,
        TrainingDatasetPolicy,
        TrainingDatasetSnapshot,
        TrainingJobSpec,
        UltralyticsLocalTrainingBackend,
    )

    project_root = tmp_path / "repo"
    worker_dir = project_root / "training_workers"
    worker_dir.mkdir(parents=True)
    (worker_dir / "ultralytics_yolo_train_worker.py").write_text("# fake worker\n", encoding="utf-8")
    snapshot_root = tmp_path / "snapshot"
    snapshot_root.mkdir()
    (snapshot_root / "data.yaml").write_text("train: images/train\nval: images/val\n", encoding="utf-8")
    snapshot = TrainingDatasetSnapshot(
        snapshot_id="snapshot.test",
        snapshot_hash="sha256:" + "1" * 64,
        root=snapshot_root,
        project_id="project.test",
        project_revision=1,
        project_hash="sha256:" + "2" * 64,
        frame_count=1,
        annotation_count=1,
        split_counts={"train": 1, "val": 0, "test": 0},
        class_counts={0: 1},
        source_counts={"manual": 1},
        excluded_annotation_count=0,
        exact_duplicate_group_count=0,
        policy=TrainingDatasetPolicy(),
    )
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    best = tmp_path / "best.pt"
    best.write_bytes(b"best")
    payload = {
        "schema": "training_backend_result_v0_1",
        "ok": True,
        "best_model_path": str(best),
        "last_model_path": "",
        "metrics": {},
        "backend_metadata": {},
    }
    seen = {}

    def fake_run(*args, **kwargs):
        seen["request"] = json.loads(kwargs["input"])
        seen["env"] = dict(kwargs["env"])
        Path(seen["request"]["result_json_path"]).write_text(json.dumps(payload), encoding="utf-8")
        return subprocess.CompletedProcess(
            args=args[0],
            returncode=0,
            # Reproduce the first real-world failure too: noisy stdout may attach
            # the legacy marker to an in-place progress line. The dedicated result
            # file remains authoritative.
            stdout="Ultralytics noisy training log\rprogress=100%AUTOMATION_STUDIO_TRAINING_RESULT_JSON=" + json.dumps(payload) + "\n",
            stderr="[TRAINING_WORKER_PHASE] train_completed\n",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setenv("PROCESSOR_ARCHITECTURE", "AMD64")
    monkeypatch.setenv("PROCESSOR_IDENTIFIER", "test-cpu")
    backend = UltralyticsLocalTrainingBackend(sys.executable, project_root=project_root)
    result = backend.run(snapshot=snapshot, spec=TrainingJobSpec(workers=0), job_dir=job_dir)

    assert isinstance(result, TrainingBackendResult)
    assert result.best_model_path == best.resolve()
    assert seen["request"]["amp"] is False
    assert seen["request"]["compile"] is False
    assert seen["request"]["pretrained"] is False
    assert Path(seen["request"]["model_cache_dir"]).name == "training_model_cache"
    assert seen["env"]["PROCESSOR_ARCHITECTURE"] == "AMD64"
    assert seen["env"]["PROCESSOR_IDENTIFIER"] == "test-cpu"
    assert "POLARS_SKIP_CPU_CHECK" not in seen["env"]
    assert (job_dir / "backend_worker_stdout.log").read_text(encoding="utf-8").startswith("Ultralytics noisy")
    assert "train_completed" in (job_dir / "backend_worker_stderr.log").read_text(encoding="utf-8")


def test_ultralytics_backend_uses_dedicated_result_file_when_real_stdout_is_empty(tmp_path: Path, monkeypatch) -> None:
    import json
    import subprocess
    import sys

    from automation_studio.training_runner import (
        TrainingBackendResult,
        TrainingDatasetPolicy,
        TrainingDatasetSnapshot,
        TrainingJobSpec,
        UltralyticsLocalTrainingBackend,
    )

    project_root = tmp_path / "repo"
    worker_dir = project_root / "training_workers"
    worker_dir.mkdir(parents=True)
    (worker_dir / "ultralytics_yolo_train_worker.py").write_text("# fake worker\n", encoding="utf-8")
    snapshot_root = tmp_path / "snapshot"
    snapshot_root.mkdir()
    (snapshot_root / "data.yaml").write_text("train: images/train\nval: images/val\n", encoding="utf-8")
    snapshot = TrainingDatasetSnapshot(
        snapshot_id="snapshot.real-empty-stdout",
        snapshot_hash="sha256:" + "3" * 64,
        root=snapshot_root,
        project_id="project.test",
        project_revision=1,
        project_hash="sha256:" + "4" * 64,
        frame_count=1,
        annotation_count=1,
        split_counts={"train": 1, "val": 0, "test": 0},
        class_counts={0: 1},
        source_counts={"manual": 1},
        excluded_annotation_count=0,
        exact_duplicate_group_count=0,
        policy=TrainingDatasetPolicy(),
    )
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    best = tmp_path / "best.pt"
    best.write_bytes(b"best")
    payload = {
        "schema": "training_backend_result_v0_1",
        "ok": True,
        "best_model_path": str(best),
        "last_model_path": "",
        "metrics": {"metrics/mAP50(B)": 0.5},
        "backend_metadata": {"source": "dedicated_result_file"},
    }
    seen = {}

    def fake_run(*args, **kwargs):
        request = json.loads(kwargs["input"])
        seen["request"] = request
        Path(request["result_json_path"]).write_text(json.dumps(payload), encoding="utf-8")
        return subprocess.CompletedProcess(
            args=args[0],
            returncode=0,
            stdout="",
            stderr=(
                '[TRAINING_WORKER_PHASE] {"phase": "train_completed"}\n'
                '[TRAINING_WORKER_PHASE] {"phase": "result_ready"}\n'
                '[TRAINING_WORKER_PHASE] {"phase": "result_committed"}\n'
            ),
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    backend = UltralyticsLocalTrainingBackend(sys.executable, project_root=project_root)
    result = backend.run(snapshot=snapshot, spec=TrainingJobSpec(workers=0), job_dir=job_dir)

    assert isinstance(result, TrainingBackendResult)
    assert result.best_model_path == best.resolve()
    assert result.metrics["metrics/mAP50(B)"] == 0.5
    assert result.backend_metadata["source"] == "dedicated_result_file"
    assert Path(seen["request"]["result_json_path"]) == job_dir / "backend_worker_result.json"
    assert (job_dir / "backend_worker_stdout.log").read_text(encoding="utf-8") == ""


def test_ultralytics_backend_protocol_missing_marker_reports_bounded_log_tails(tmp_path: Path, monkeypatch) -> None:
    import subprocess
    import sys

    from automation_studio.training_runner import (
        TrainingDatasetPolicy,
        TrainingDatasetSnapshot,
        TrainingJobSpec,
        UltralyticsLocalTrainingBackend,
    )

    project_root = tmp_path / "repo"
    worker_dir = project_root / "training_workers"
    worker_dir.mkdir(parents=True)
    (worker_dir / "ultralytics_yolo_train_worker.py").write_text("# fake worker\n", encoding="utf-8")
    snapshot_root = tmp_path / "snapshot"
    snapshot_root.mkdir()
    (snapshot_root / "data.yaml").write_text("train: images/train\nval: images/val\n", encoding="utf-8")
    snapshot = TrainingDatasetSnapshot(
        snapshot_id="snapshot.test",
        snapshot_hash="sha256:" + "1" * 64,
        root=snapshot_root,
        project_id="project.test",
        project_revision=1,
        project_hash="sha256:" + "2" * 64,
        frame_count=1,
        annotation_count=1,
        split_counts={"train": 1, "val": 0, "test": 0},
        class_counts={0: 1},
        source_counts={"manual": 1},
        excluded_annotation_count=0,
        exact_duplicate_group_count=0,
        policy=TrainingDatasetPolicy(),
    )
    job_dir = tmp_path / "job"
    job_dir.mkdir()

    def fake_run(*args, **kwargs):
        return subprocess.CompletedProcess(
            args=args[0],
            returncode=0,
            stdout="ultralytics-tail-without-protocol",
            stderr="worker-stderr-tail",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    backend = UltralyticsLocalTrainingBackend(sys.executable, project_root=project_root)
    with pytest.raises(TrainingRunnerError) as error:
        backend.run(snapshot=snapshot, spec=TrainingJobSpec(workers=0), job_dir=job_dir)
    assert error.value.code == "TRAINING_BACKEND_PROTOCOL_INVALID"
    assert "stdout_tail='ultralytics-tail-without-protocol'" in error.value.detail
    assert "stderr_tail='worker-stderr-tail'" in error.value.detail
    assert str(job_dir / "backend_worker_stdout.log") in error.value.detail
    assert str(job_dir / "backend_worker_stderr.log") in error.value.detail
