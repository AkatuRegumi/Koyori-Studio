from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import struct
import sys
import traceback
from typing import Any

RESULT_SCHEMA = "training_backend_result_v0_1"
REQUEST_SCHEMA = "ultralytics_yolo_train_worker_request_v0_1"
RESULT_MARKER = "AUTOMATION_STUDIO_TRAINING_RESULT_JSON="
_INVISIBLE_MODEL_SPEC_CHARS = {"\u200b", "\u200c", "\u200d", "\ufeff"}


def _normalize_model_spec(value: Any) -> str:
    """Normalize a human-entered model identifier without rewriting real paths."""

    text = str(value or "").strip().strip('"').strip("'")
    text = "".join(ch for ch in text if ch not in _INVISIBLE_MODEL_SPEC_CHARS)
    return text.strip()


def _phase(name: str, **facts: Any) -> None:
    payload = {"phase": name, **facts}
    sys.stderr.write("[TRAINING_WORKER_PHASE] " + json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
    sys.stderr.flush()


def main() -> int:
    try:
        _phase("request_read_started")
        request = json.loads(sys.stdin.read())
        if not isinstance(request, dict) or request.get("schema") != REQUEST_SCHEMA:
            raise ValueError("TRAINING_WORKER_REQUEST_SCHEMA_INVALID")
        _phase("request_validated")

        _phase("imports_started")
        machine = platform.machine()
        pointer_bits = struct.calcsize("P") * 8
        _phase(
            "platform_probe",
            platform_machine=str(machine),
            pointer_bits=int(pointer_bits),
            processor_architecture=str(os.environ.get("PROCESSOR_ARCHITECTURE", "")),
            processor_architew6432=str(os.environ.get("PROCESSOR_ARCHITEW6432", "")),
        )
        if os.name == "nt" and not str(machine).strip():
            raise RuntimeError("TRAINING_WORKER_WINDOWS_MACHINE_UNRESOLVED")
        from ultralytics import YOLO, __version__ as ultralytics_version
        from ultralytics.utils.downloads import GITHUB_ASSETS_NAMES, attempt_download_asset
        import torch
        import polars as pl
        # Exercise the exact dependency Ultralytics imports later while saving results,
        # so a broken Polars runtime fails before model construction/GPU work.
        pl.DataFrame({"probe": [1]}).write_csv()
        _phase(
            "imports_completed",
            ultralytics_version=str(ultralytics_version),
            torch_version=str(torch.__version__),
            polars_version=str(pl.__version__),
            torch_cuda_runtime=str(getattr(getattr(torch, "version", None), "cuda", "") or ""),
            cuda_available=bool(torch.cuda.is_available()),
            cuda_device_count=int(torch.cuda.device_count()) if torch.cuda.is_available() else 0,
            platform_machine=str(machine),
            pointer_bits=int(pointer_bits),
        )

        device = request["device"]
        if str(device).strip() not in {"cpu", "mps"} and not torch.cuda.is_available():
            raise RuntimeError("TRAINING_WORKER_CUDA_REQUIRED_BUT_UNAVAILABLE")

        raw_base_model = str(request["base_model"])
        base_model = _normalize_model_spec(raw_base_model)
        if not base_model:
            raise RuntimeError("TRAINING_BASE_MODEL_REQUIRED")
        _phase(
            "model_spec_normalized",
            base_model=base_model,
            changed=raw_base_model != base_model,
            raw_length=len(raw_base_model),
            normalized_length=len(base_model),
        )

        model_path = Path(base_model)
        if model_path.suffix.lower() == ".pt" and not model_path.is_file():
            if model_path.name != base_model:
                raise RuntimeError(f"TRAINING_BASE_MODEL_FILE_NOT_FOUND:{base_model}")
            if base_model not in GITHUB_ASSETS_NAMES:
                raise RuntimeError(f"TRAINING_PRETRAINED_ASSET_UNRECOGNIZED:{base_model}")
            cache_root_raw = str(request.get("model_cache_dir", "") or "").strip()
            if not cache_root_raw:
                raise RuntimeError("TRAINING_MODEL_CACHE_DIR_MISSING")
            cache_root = Path(cache_root_raw).expanduser().resolve(strict=False)
            cache_root.mkdir(parents=True, exist_ok=True)
            cached_model = cache_root / base_model
            _phase(
                "pretrained_asset_resolve_started",
                base_model=base_model,
                cache_path=str(cached_model),
            )
            resolved = Path(attempt_download_asset(cached_model)).expanduser().resolve(strict=False)
            if not resolved.is_file():
                raise RuntimeError(f"TRAINING_PRETRAINED_ASSET_NOT_FOUND:{base_model}:{resolved}")
            base_model = str(resolved)
            _phase(
                "pretrained_asset_resolve_completed",
                base_model=Path(base_model).name,
                resolved_model=base_model,
            )

        _phase("model_construct_started", base_model=base_model)
        model = YOLO(base_model)
        _phase("model_construct_completed", base_model=base_model)

        train_args = {
            "data": str(request["dataset_yaml"]),
            "epochs": int(request["epochs"]),
            "imgsz": int(request["imgsz"]),
            "batch": int(request["batch"]),
            "device": device,
            "workers": int(request["workers"]),
            "project": str(request["project"]),
            "name": str(request["name"]),
            "exist_ok": False,
            "cache": False,
            "save": True,
            "verbose": True,
            # Pin scratch/offline-safe smoke semantics instead of inheriting
            # Ultralytics defaults that may drift or trigger extra model checks.
            "pretrained": bool(request.get("pretrained", False)),
            "amp": bool(request.get("amp", False)),
            "compile": bool(request.get("compile", False)),
        }
        _phase(
            "train_started",
            dataset_yaml=train_args["data"],
            device=str(train_args["device"]),
            workers=int(train_args["workers"]),
            amp=bool(train_args["amp"]),
            compile=bool(train_args["compile"]),
            pretrained=bool(train_args["pretrained"]),
        )
        results = model.train(**train_args)
        _phase("train_completed")

        save_dir = Path(str(getattr(results, "save_dir", "") or "")).resolve(strict=False)
        best = save_dir / "weights" / "best.pt"
        last = save_dir / "weights" / "last.pt"
        if not best.is_file():
            raise RuntimeError(f"TRAINING_BEST_MODEL_NOT_FOUND:{best}")
        metrics: dict[str, Any] = {}
        raw_dict = getattr(results, "results_dict", None)
        if isinstance(raw_dict, dict):
            for key, value in raw_dict.items():
                if isinstance(value, (int, float, str, bool)) or value is None:
                    metrics[str(key)] = value
        payload = {
            "schema": RESULT_SCHEMA,
            "ok": True,
            "best_model_path": str(best),
            "last_model_path": str(last) if last.is_file() else "",
            "metrics": metrics,
            "backend_metadata": {
                "backend_id": "ultralytics_yolo_local_v0_1",
                "ultralytics_version": str(ultralytics_version),
                "torch_version": str(torch.__version__),
                "polars_version": str(pl.__version__),
                "torch_cuda_runtime": str(getattr(getattr(torch, "version", None), "cuda", "") or ""),
                "cuda_available": bool(torch.cuda.is_available()),
                "cuda_device_count": int(torch.cuda.device_count()) if torch.cuda.is_available() else 0,
                "dataset_snapshot_id": request.get("dataset_snapshot_id", ""),
                "dataset_snapshot_hash": request.get("dataset_snapshot_hash", ""),
                "amp": bool(request.get("amp", False)),
                "compile": bool(request.get("compile", False)),
                "pretrained": bool(request.get("pretrained", False)),
                "workers": int(request["workers"]),
                "platform_machine": str(machine),
                "pointer_bits": int(pointer_bits),
            },
        }
        _phase("result_ready", best_model_path=str(best))

        # The structured result is committed through a dedicated file supplied by
        # the parent. Real Ultralytics versions may replace/rebind sys.stdout while
        # training, so stdout is diagnostic only and must never be the sole IPC
        # transport for the final result. Keep the write atomic so the parent never
        # consumes a partially-written success record.
        result_json_path_raw = str(request.get("result_json_path", "") or "").strip()
        if not result_json_path_raw:
            raise RuntimeError("TRAINING_WORKER_RESULT_PATH_MISSING")
        result_json_path = Path(result_json_path_raw).expanduser().resolve(strict=False)
        result_json_path.parent.mkdir(parents=True, exist_ok=True)
        result_json_text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        result_tmp_path = result_json_path.with_name(result_json_path.name + ".tmp")
        result_tmp_path.write_text(result_json_text, encoding="utf-8")
        os.replace(result_tmp_path, result_json_path)
        _phase("result_committed", result_json_path=str(result_json_path), best_model_path=str(best))

        # Preserve the old marker as best-effort human/legacy diagnostics only.
        # It is deliberately not authoritative because a library may redirect the
        # Python-level stdout object even while the subprocess itself exits 0.
        try:
            sys.stdout.write("\n" + RESULT_MARKER + result_json_text + "\n")
            sys.stdout.flush()
        except Exception:
            pass
        return 0
    except Exception:
        _phase("failed")
        traceback.print_exc(file=sys.stderr)
        sys.stderr.flush()
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
