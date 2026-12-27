from __future__ import annotations

from automation_studio.background_work_diagnostics import observe_background_work

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol
import csv
import io
import importlib.util
import os
import shutil
import subprocess
import tempfile
import time

from automation_studio.runtime_plan.ocr_runtime import OCRBackendRequest, OCRBackendResult
from automation_studio.ocr_languages import (
    OCR_ENVIRONMENT_READINESS_CONTRACT,
    OCR_LANGUAGE_SELECTOR_CONTRACT,
    OCR_RECOMMENDED_ENVIRONMENT_LANGUAGES,
    language_preset_manifest,
    missing_languages,
)

OCR_HOST_BACKEND_ADAPTER_CONTRACT = "ocr_host_backend_adapter_v0_1"
OCR_BACKEND_REGISTRY_SCHEMA = "ocr_backend_registry_v0_1"
OCR_IMAGE_FRAME_SCHEMA = "ocr_image_frame_v0_1"
OCR_BACKEND_STATUS_SCHEMA = "ocr_backend_status_v0_1"

OCR_ERROR_UNAVAILABLE = "backend_unavailable"
OCR_ERROR_INVALID_FRAME = "invalid_frame"
OCR_ERROR_TIMEOUT = "backend_timeout"
OCR_ERROR_EXECUTION = "backend_execution_failed"
OCR_ERROR_PARSE = "backend_result_parse_failed"
RAPIDOCR_DEFAULT_UNCLIP_RATIO = 1.2


@dataclass(frozen=True)
class OCRImageFrame:
    png_bytes: bytes
    width: int
    height: int
    frame_id: str = ""
    coordinate_space: str = "screen"
    origin_x: int = 0
    origin_y: int = 0
    source_id: str = ""
    source_type: str = ""
    capture_backend: str = ""
    captured_at: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = OCR_IMAGE_FRAME_SCHEMA

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not isinstance(self.png_bytes, (bytes, bytearray)) or not self.png_bytes:
            errors.append("png_bytes is empty")
        if int(self.width or 0) <= 0 or int(self.height or 0) <= 0:
            errors.append("frame dimensions must be positive")
        return errors

    def manifest(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "width": int(self.width),
            "height": int(self.height),
            "frame_id": str(self.frame_id),
            "coordinate_space": str(self.coordinate_space),
            "origin_x": int(self.origin_x),
            "origin_y": int(self.origin_y),
            "source_id": str(self.source_id),
            "source_type": str(self.source_type),
            "capture_backend": str(self.capture_backend),
            "captured_at": str(self.captured_at),
            "png_size": len(self.png_bytes),
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class OCRBackendStatus:
    backend_id: str
    label: str
    available: bool
    detail: str = ""
    version: str = ""
    capabilities: tuple[str, ...] = ()
    languages: tuple[str, ...] = ()
    environment: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    schema_version: str = OCR_BACKEND_STATUS_SCHEMA
    contract: str = OCR_HOST_BACKEND_ADAPTER_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["capabilities"] = list(self.capabilities)
        data["languages"] = list(self.languages)
        data["environment"] = dict(self.environment)
        return data


class OCRBackendAdapter(Protocol):
    backend_id: str
    label: str

    def probe(self) -> OCRBackendStatus:
        ...

    def recognize(self, frame: OCRImageFrame, request: OCRBackendRequest) -> OCRBackendResult:
        ...


def _absolute_box(box: dict[str, Any], frame: OCRImageFrame) -> dict[str, Any]:
    result = dict(box)
    x = int(float(result.get("x", result.get("left", 0)) or 0))
    y = int(float(result.get("y", result.get("top", 0)) or 0))
    width = max(0, int(float(result.get("width", 0) or 0)))
    height = max(0, int(float(result.get("height", 0) or 0)))
    x += int(frame.origin_x)
    y += int(frame.origin_y)
    result.update({
        "x": x,
        "y": y,
        "width": width,
        "height": height,
        "left": x,
        "top": y,
        "right": x + width,
        "bottom": y + height,
        "center_x": x + width // 2,
        "center_y": y + height // 2,
        "coordinate_space": frame.coordinate_space,
    })
    return result


class TesseractCliOCRAdapter:
    backend_id = "tesseract_cli"
    label = "Tesseract CLI"

    def __init__(self, executable: str | None = None, tessdata_dir: str | None = None) -> None:
        configured = str(executable or os.environ.get("AUTOMATION_STUDIO_TESSERACT_CMD", "") or "").strip()
        discovered = shutil.which("tesseract") or ""
        if not configured and not discovered and os.name == "nt":
            candidates = [
                Path(os.environ.get("PROGRAMFILES", "")) / "Tesseract-OCR" / "tesseract.exe",
                Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Tesseract-OCR" / "tesseract.exe",
                Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Tesseract-OCR" / "tesseract.exe",
            ]
            discovered = next((str(path) for path in candidates if str(path) and path.is_file()), "")
        self.executable = configured or discovered
        self.tessdata_dir = self._discover_tessdata_dir(tessdata_dir)

    def _discover_tessdata_dir(self, explicit: str | None) -> str:
        configured = str(explicit or os.environ.get("AUTOMATION_STUDIO_TESSDATA_DIR", "") or "").strip()
        candidates: list[Path] = []
        if configured:
            candidates.append(Path(configured))
        ocr_home = str(os.environ.get("AUTOMATION_STUDIO_OCR_HOME", "") or "").strip()
        if ocr_home:
            candidates.append(Path(ocr_home) / "tessdata")
        candidates.append(Path(__file__).resolve().parents[2] / "ocr_env" / "tessdata")
        candidates.append(Path.cwd() / "ocr_env" / "tessdata")
        if self.executable:
            candidates.append(Path(self.executable).resolve().parent / "tessdata")
        for path in candidates:
            try:
                if path.is_dir():
                    return str(path.resolve())
            except OSError:
                continue
        return str(Path(configured).expanduser()) if configured else ""

    @staticmethod
    def _subprocess_window_kwargs() -> dict[str, Any]:
        flags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0) or 0) if os.name == "nt" else 0
        return {"creationflags": flags} if flags else {}

    def _tessdata_args(self) -> list[str]:
        return ["--tessdata-dir", self.tessdata_dir] if self.tessdata_dir else []

    def _list_languages(self) -> tuple[str, ...]:
        if not self.executable:
            return ()
        completed = subprocess.run(
            [self.executable, *self._tessdata_args(), "--list-langs"],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
            **self._subprocess_window_kwargs(),
        )
        if completed.returncode != 0:
            return ()
        lines = (completed.stdout or "").splitlines()
        languages: list[str] = []
        for line in lines:
            item = line.strip()
            if not item or item.lower().startswith("list of available languages"):
                continue
            if item not in languages:
                languages.append(item)
        return tuple(languages)

    def probe(self) -> OCRBackendStatus:
        environment = {
            "tessdata_dir": self.tessdata_dir,
            "project_local_tessdata_supported": True,
            "recommended_languages": list(OCR_RECOMMENDED_ENVIRONMENT_LANGUAGES),
        }
        if not self.executable:
            return OCRBackendStatus(
                self.backend_id,
                self.label,
                False,
                "未找到 tesseract 可执行文件；推荐先运行 setup_ocr_environment.bat 安装 RapidOCR，或安装 Tesseract 后设置 AUTOMATION_STUDIO_TESSERACT_CMD。",
                capabilities=("text", "confidence", "words", "boxes", "languages"),
                environment=environment,
                error_code=OCR_ERROR_UNAVAILABLE,
            )
        try:
            completed = subprocess.run(
                [self.executable, "--version"],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
                **self._subprocess_window_kwargs(),
            )
            first_line = (completed.stdout or completed.stderr or "").splitlines()
            version = first_line[0].strip() if first_line else ""
            if completed.returncode != 0:
                return OCRBackendStatus(
                    self.backend_id,
                    self.label,
                    False,
                    f"tesseract --version 返回 {completed.returncode}: {(completed.stderr or '').strip()}",
                    version=version,
                    capabilities=("text", "confidence", "words", "boxes", "languages"),
                    environment=environment,
                    error_code=OCR_ERROR_UNAVAILABLE,
                )
            languages = self._list_languages()
            environment["installed_languages"] = list(languages)
            environment["missing_recommended_languages"] = list(
                missing_languages(OCR_RECOMMENDED_ENVIRONMENT_LANGUAGES, languages)
            )
            detail = f"executable={self.executable}"
            if self.tessdata_dir:
                detail += f"; tessdata={self.tessdata_dir}"
            detail += "; languages=" + (",".join(languages) if languages else "<none>")
            return OCRBackendStatus(
                self.backend_id,
                self.label,
                True,
                detail,
                version=version,
                capabilities=("text", "confidence", "words", "boxes", "languages"),
                languages=languages,
                environment=environment,
            )
        except Exception as exc:
            return OCRBackendStatus(
                self.backend_id,
                self.label,
                False,
                f"探测失败：{type(exc).__name__}: {exc}",
                capabilities=("text", "confidence", "words", "boxes", "languages"),
                environment=environment,
                error_code=OCR_ERROR_UNAVAILABLE,
            )

    @observe_background_work('runtime_adapters.ocr_backend_registry.TesseractCliOCRAdapter.recognize', counter='ocr_calls')
    def recognize(self, frame: OCRImageFrame, request: OCRBackendRequest) -> OCRBackendResult:
        errors = frame.validate()
        if errors:
            return OCRBackendResult(
                ok=False,
                backend_id=self.backend_id,
                detail=f"{OCR_ERROR_INVALID_FRAME}: {'; '.join(errors)}",
                raw={"error_code": OCR_ERROR_INVALID_FRAME, "frame": frame.manifest()},
            )
        status = self.probe()
        if not status.available:
            return OCRBackendResult(
                ok=False,
                backend_id=self.backend_id,
                detail=f"{OCR_ERROR_UNAVAILABLE}: {status.detail}",
                raw={"error_code": OCR_ERROR_UNAVAILABLE, "backend_status": status.to_dict()},
            )
        required_languages = tuple(request.languages or ("eng",))
        missing = missing_languages(required_languages, status.languages)
        if missing:
            return OCRBackendResult(
                ok=False,
                backend_id=self.backend_id,
                detail=f"{OCR_ERROR_UNAVAILABLE}: 缺少 Tesseract 语言包 {','.join(missing)}；运行 setup_ocr_environment.bat 可准备 eng + chi_sim。",
                raw={
                    "error_code": OCR_ERROR_UNAVAILABLE,
                    "missing_languages": list(missing),
                    "backend_status": status.to_dict(),
                },
            )
        try:
            timeout_ms = max(100, int(float(request.params.get("backend_timeout_ms", 10000) or 10000)))
        except Exception:
            timeout_ms = 10000
        language = "+".join(required_languages)
        psm = str(request.params.get("tesseract_psm", "6") or "6")
        started = time.perf_counter()
        path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(prefix="automation_studio_ocr_", suffix=".png", delete=False) as temp:
                temp.write(frame.png_bytes)
                path = Path(temp.name)
            command = [self.executable, str(path), "stdout", "-l", language, "--psm", psm, *self._tessdata_args(), "tsv"]
            completed = subprocess.run(
                command,
                capture_output=True,
                timeout=timeout_ms / 1000.0,
                check=False,
                **self._subprocess_window_kwargs(),
            )
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            stderr = completed.stderr.decode("utf-8", errors="replace").strip()
            if completed.returncode != 0:
                return OCRBackendResult(
                    ok=False,
                    backend_id=self.backend_id,
                    detail=f"{OCR_ERROR_EXECUTION}: exit={completed.returncode} {stderr}",
                    raw={
                        "error_code": OCR_ERROR_EXECUTION,
                        "returncode": completed.returncode,
                        "stderr": stderr,
                        "elapsed_ms": elapsed_ms,
                        "command": [self.executable, "<bounded_frame.png>", "stdout", "-l", language, "--psm", psm, *self._tessdata_args(), "tsv"],
                        "frame": frame.manifest(),
                        "temporary_input_file": True,
                        "temporary_input_retained": False,
                    },
                )
            tsv = completed.stdout.decode("utf-8", errors="replace")
            parsed = self._parse_tsv(tsv, frame)
            parsed.raw.update({
                "elapsed_ms": elapsed_ms,
                "language": language,
                "psm": psm,
                "stderr": stderr,
                "frame": frame.manifest(),
                "backend_status": status.to_dict(),
                "temporary_input_file": True,
                "temporary_input_retained": False,
            })
            return parsed
        except subprocess.TimeoutExpired as exc:
            return OCRBackendResult(
                ok=False,
                backend_id=self.backend_id,
                detail=f"{OCR_ERROR_TIMEOUT}: {timeout_ms}ms",
                raw={"error_code": OCR_ERROR_TIMEOUT, "timeout_ms": timeout_ms, "exception": str(exc), "frame": frame.manifest()},
            )
        except Exception as exc:
            return OCRBackendResult(
                ok=False,
                backend_id=self.backend_id,
                detail=f"{OCR_ERROR_EXECUTION}: {type(exc).__name__}: {exc}",
                raw={"error_code": OCR_ERROR_EXECUTION, "exception": type(exc).__name__, "frame": frame.manifest()},
            )
        finally:
            if path is not None:
                try:
                    path.unlink(missing_ok=True)
                except Exception:
                    pass

    def _parse_tsv(self, tsv: str, frame: OCRImageFrame) -> OCRBackendResult:
        try:
            reader = csv.DictReader(io.StringIO(tsv), delimiter="\t")
            words: list[dict[str, Any]] = []
            grouped_lines: dict[tuple[int, int, int, int], list[str]] = {}
            confidence_values: list[float] = []
            for row in reader:
                text = str(row.get("text", "") or "").strip()
                try:
                    confidence = float(row.get("conf", -1) or -1)
                except Exception:
                    confidence = -1.0
                if not text or confidence < 0:
                    continue
                confidence = max(0.0, min(1.0, confidence / 100.0))
                local_box = {
                    "x": int(float(row.get("left", 0) or 0)),
                    "y": int(float(row.get("top", 0) or 0)),
                    "width": int(float(row.get("width", 0) or 0)),
                    "height": int(float(row.get("height", 0) or 0)),
                }
                words.append({"text": text, "confidence": confidence, "box": _absolute_box(local_box, frame)})
                confidence_values.append(confidence)
                key = tuple(int(float(row.get(field, 0) or 0)) for field in ("page_num", "block_num", "par_num", "line_num"))
                grouped_lines.setdefault(key, []).append(text)
            lines = [" ".join(items).strip() for items in grouped_lines.values() if items]
            text = "\n".join(lines).strip()
            boxes = [dict(item["box"]) for item in words]
            confidence = sum(confidence_values) / len(confidence_values) if confidence_values else 0.0
            return OCRBackendResult(
                ok=True,
                text=text,
                confidence=confidence,
                lines=lines,
                words=words,
                boxes=boxes,
                backend_id=self.backend_id,
                detail=f"words={len(words)} lines={len(lines)}",
                raw={"error_code": "", "word_count": len(words), "line_count": len(lines)},
            )
        except Exception as exc:
            return OCRBackendResult(
                ok=False,
                backend_id=self.backend_id,
                detail=f"{OCR_ERROR_PARSE}: {type(exc).__name__}: {exc}",
                raw={"error_code": OCR_ERROR_PARSE, "exception": type(exc).__name__, "frame": frame.manifest()},
            )


class RapidOCROnnxAdapter:
    backend_id = "rapidocr"
    label = "RapidOCR (optional)"

    def __init__(self) -> None:
        # Keep UI/application startup cheap: package discovery is lightweight, while
        # importing RapidOCR and constructing its model-backed engine is deferred
        # until an observation runtime prepares it or a direct recognition request.
        self._engine: Any | None = None
        self._engine_type = ""
        self._import_error = ""
        self._engine_initialization_count = 0
        self._recognize_count = 0

    @staticmethod
    def _detect_provider() -> str:
        # This check must remain inside the adapter contract: probe() may be called
        # frequently by UI readiness surfaces and must never import/model-initialize.
        if importlib.util.find_spec("rapidocr") is not None:
            return "rapidocr"
        if importlib.util.find_spec("rapidocr_onnxruntime") is not None:
            return "rapidocr_onnxruntime"
        return ""

    def _ensure_engine(self, *, width: int = 320, height: int = 48) -> tuple[bool, str]:
        if self._engine is not None:
            return True, ""
        provider = self._detect_provider()
        if not provider:
            self._import_error = "rapidocr and rapidocr_onnxruntime are not installed"
            return False, self._import_error
        try:
            if provider == "rapidocr":
                from rapidocr import RapidOCR  # type: ignore
            else:
                from rapidocr_onnxruntime import RapidOCR  # type: ignore
            self._engine = RapidOCR()
            self._engine_type = provider
            # Session construction leaves first-execution/shape work deferred.
            # Prepare the declared OCR extent before a decision frame is acquired.
            # These model outputs are discarded; only recognize() reads evidence.
            import numpy as np  # type: ignore
            image = np.zeros((height, width, 3), dtype=np.uint8)
            self._engine.text_det(image)
            self._engine.text_cls([image])
            if provider == "rapidocr":
                self._engine.recognize_txt([image])
            else:
                self._engine.text_rec([image])
            self._engine_initialization_count = int(getattr(self, "_engine_initialization_count", 0) or 0) + 1
            self._import_error = ""
            return True, ""
        except Exception as exc:
            self._engine = None
            self._engine_type = ""
            self._import_error = f"{provider}={type(exc).__name__}: {exc}"
            return False, self._import_error

    def prepare(self, *, width: int = 320, height: int = 48) -> tuple[bool, str]:
        """Prepare model execution before an observation acquires its frame."""
        return self._ensure_engine(width=width, height=height)

    @observe_background_work('runtime_adapters.ocr_backend_registry.RapidOCROnnxAdapter.probe', counter='probe_calls')
    def probe(self) -> OCRBackendStatus:
        provider = self._engine_type or self._detect_provider()
        if not provider:
            return OCRBackendStatus(
                self.backend_id,
                self.label,
                False,
                "可选 RapidOCR 包未安装。",
                capabilities=("text", "confidence", "words", "boxes", "builtin_chinese_english"),
                languages=("eng", "chi_sim"),
                environment={
                    "install_command": ".venv\\Scripts\\python.exe -m pip install --upgrade rapidocr onnxruntime",
                    "built_in_profile": "chinese_english",
                    "engine_initialization": "lazy_on_first_recognize_or_observation_prepare",
                    "engine_ready": False,
                    "engine_initialization_count": int(getattr(self, "_engine_initialization_count", 0) or 0),
                    "recognize_count": int(getattr(self, "_recognize_count", 0) or 0),
                },
                error_code=OCR_ERROR_UNAVAILABLE,
            )
        if self._import_error and self._engine is None:
            return OCRBackendStatus(
                self.backend_id,
                self.label,
                False,
                f"RapidOCR 延迟初始化失败：{self._import_error}",
                capabilities=("text", "confidence", "words", "boxes", "builtin_chinese_english"),
                languages=("eng", "chi_sim"),
                environment={
                    "provider": provider,
                    "built_in_profile": "chinese_english",
                    "engine_initialization": "lazy_on_first_recognize_or_observation_prepare",
                    "engine_ready": False,
                    "engine_initialization_count": int(getattr(self, "_engine_initialization_count", 0) or 0),
                    "recognize_count": int(getattr(self, "_recognize_count", 0) or 0),
                },
                error_code=OCR_ERROR_UNAVAILABLE,
            )
        return OCRBackendStatus(
            self.backend_id,
            self.label,
            True,
            f"provider={provider} engine={'ready' if self._engine is not None else 'lazy'}",
            capabilities=("text", "confidence", "words", "boxes", "builtin_chinese_english"),
            languages=("eng", "chi_sim"),
            environment={
                "provider": provider,
                "built_in_profile": "chinese_english",
                "language_selector_advisory_only": True,
                "engine_initialization": "lazy_on_first_recognize_or_observation_prepare",
                "engine_ready": bool(self._engine is not None),
                "engine_initialization_count": int(getattr(self, "_engine_initialization_count", 0) or 0),
                "recognize_count": int(getattr(self, "_recognize_count", 0) or 0),
            },
        )

    @observe_background_work('runtime_adapters.ocr_backend_registry.RapidOCROnnxAdapter.recognize', counter='ocr_calls')
    def recognize(self, frame: OCRImageFrame, request: OCRBackendRequest) -> OCRBackendResult:
        errors = frame.validate()
        if errors:
            return OCRBackendResult(ok=False, backend_id=self.backend_id, detail=f"{OCR_ERROR_INVALID_FRAME}: {'; '.join(errors)}", raw={"error_code": OCR_ERROR_INVALID_FRAME})
        status = self.probe()
        if not status.available:
            return OCRBackendResult(ok=False, backend_id=self.backend_id, detail=f"{OCR_ERROR_UNAVAILABLE}: {status.detail}", raw={"error_code": OCR_ERROR_UNAVAILABLE, "backend_status": status.to_dict()})
        ready, init_error = self._ensure_engine(width=frame.width, height=frame.height)
        if not ready or self._engine is None:
            failed_status = self.probe()
            return OCRBackendResult(
                ok=False,
                backend_id=self.backend_id,
                detail=f"{OCR_ERROR_UNAVAILABLE}: RapidOCR 延迟初始化失败：{init_error}",
                raw={"error_code": OCR_ERROR_UNAVAILABLE, "backend_status": failed_status.to_dict()},
            )
        self._recognize_count = int(getattr(self, "_recognize_count", 0) or 0) + 1
        started = time.perf_counter()
        try:
            import cv2  # type: ignore
            import numpy as np  # type: ignore
            image = cv2.imdecode(np.frombuffer(frame.png_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
            if image is None:
                raise ValueError("cv2.imdecode returned None")
            # The upstream 1.6 expansion admitted a tall insertion caret into
            # the recognition crop in the captured Windows failure. Use the
            # engine's existing geometric margin parameter, without changing
            # pixels, predicted characters, confidence or effect comparison.
            unclip_ratio = float(request.params.get("unclip_ratio", RAPIDOCR_DEFAULT_UNCLIP_RATIO))
            raw_result = self._engine(image, unclip_ratio=unclip_ratio)
            if all(hasattr(raw_result, name) for name in ("boxes", "txts", "scores")):
                boxes = getattr(raw_result, "boxes", None)
                txts = getattr(raw_result, "txts", None)
                scores = getattr(raw_result, "scores", None)
                entries = list(zip(boxes if boxes is not None else [], txts if txts is not None else [], scores if scores is not None else []))
                result_api = "rapidocr_output"
            else:
                entries = raw_result[0] if isinstance(raw_result, tuple) else raw_result
                entries = entries or []
                result_api = "legacy_sequence"
            words: list[dict[str, Any]] = []
            for item in entries:
                if not isinstance(item, (list, tuple)) or len(item) < 3:
                    continue
                polygon, text, score = item[0], str(item[1] or ""), float(item[2] or 0.0)
                xs = [int(float(point[0])) for point in polygon]
                ys = [int(float(point[1])) for point in polygon]
                local_box = {
                    "x": min(xs) if xs else 0,
                    "y": min(ys) if ys else 0,
                    "width": (max(xs) - min(xs)) if xs else 0,
                    "height": (max(ys) - min(ys)) if ys else 0,
                }
                normalized_polygon = [
                    [float(point[0]), float(point[1])]
                    for point in polygon
                ]
                words.append({
                    "text": text,
                    "confidence": max(0.0, min(1.0, score)),
                    "box": _absolute_box(local_box, frame),
                    "polygon": normalized_polygon,
                })
            lines = [item["text"] for item in words if item["text"]]
            confidence = sum(float(item["confidence"]) for item in words) / len(words) if words else 0.0
            return OCRBackendResult(
                ok=True,
                text="\n".join(lines),
                confidence=confidence,
                lines=lines,
                words=words,
                boxes=[dict(item["box"]) for item in words],
                backend_id=self.backend_id,
                detail=f"words={len(words)} provider={self._engine_type}",
                raw={
                    "error_code": "",
                    "unclip_ratio": unclip_ratio,
                    "elapsed_ms": (time.perf_counter() - started) * 1000.0,
                    "backend_status": self.probe().to_dict(),
                    "adapter_diagnostics": {
                        "engine_ready": bool(self._engine is not None),
                        "engine_initialization_count": int(getattr(self, "_engine_initialization_count", 0) or 0),
                        "recognize_count": int(getattr(self, "_recognize_count", 0) or 0),
                        "provider": str(self._engine_type or ""),
                        "engine_reused": bool(int(getattr(self, "_engine_initialization_count", 0) or 0) == 1 and int(getattr(self, "_recognize_count", 0) or 0) > 1),
                    },
                    "frame": frame.manifest(),
                    "result_api": result_api,
                },
            )
        except Exception as exc:
            return OCRBackendResult(
                ok=False,
                backend_id=self.backend_id,
                detail=f"{OCR_ERROR_EXECUTION}: {type(exc).__name__}: {exc}",
                raw={
                    "error_code": OCR_ERROR_EXECUTION,
                    "exception": type(exc).__name__,
                    "adapter_diagnostics": {
                        "engine_ready": bool(self._engine is not None),
                        "engine_initialization_count": int(getattr(self, "_engine_initialization_count", 0) or 0),
                        "recognize_count": int(getattr(self, "_recognize_count", 0) or 0),
                        "provider": str(self._engine_type or ""),
                        "engine_reused": bool(int(getattr(self, "_engine_initialization_count", 0) or 0) == 1 and int(getattr(self, "_recognize_count", 0) or 0) > 1),
                    },
                    "frame": frame.manifest(),
                },
            )


class OCRBackendRegistry:
    def __init__(self, adapters: list[OCRBackendAdapter] | None = None) -> None:
        self._adapters: dict[str, OCRBackendAdapter] = {}
        for adapter in adapters or [RapidOCROnnxAdapter(), TesseractCliOCRAdapter()]:
            self.register(adapter)

    def register(self, adapter: OCRBackendAdapter) -> None:
        backend_id = str(getattr(adapter, "backend_id", "") or "").strip()
        if not backend_id:
            raise ValueError("OCR adapter backend_id is required")
        self._adapters[backend_id] = adapter

    def backend_ids(self) -> list[str]:
        return sorted(self._adapters)

    def statuses(self) -> list[OCRBackendStatus]:
        return [self._adapters[backend_id].probe() for backend_id in self.backend_ids()]

    def status_map(self) -> dict[str, dict[str, Any]]:
        return {status.backend_id: status.to_dict() for status in self.statuses()}

    def resolve(self, backend_id: str) -> tuple[OCRBackendAdapter | None, OCRBackendStatus]:
        requested = str(backend_id or "auto").strip().lower()
        if requested in {"", "host", "auto"}:
            for preferred in ("rapidocr", "tesseract_cli"):
                adapter = self._adapters.get(preferred)
                if adapter is None:
                    continue
                status = adapter.probe()
                if status.available:
                    return adapter, status
            statuses = self.statuses()
            detail = "; ".join(f"{item.backend_id}: {item.detail}" for item in statuses) or "no OCR adapters registered"
            return None, OCRBackendStatus("auto", "Auto OCR", False, detail, error_code=OCR_ERROR_UNAVAILABLE)
        adapter = self._adapters.get(requested)
        if adapter is None:
            return None, OCRBackendStatus(requested, requested, False, f"未注册 OCR backend：{requested}", error_code=OCR_ERROR_UNAVAILABLE)
        return adapter, adapter.probe()

    def prepare(self, backend_id: str, *, width: int = 320, height: int = 48) -> OCRBackendStatus:
        adapter, status = self.resolve(backend_id)
        if adapter is None or not status.available:
            return status
        prepare = getattr(adapter, "prepare", None)
        if callable(prepare):
            prepare(width=width, height=height)
            return adapter.probe()
        return status

    def execute(self, backend_id: str, frame: OCRImageFrame, request: OCRBackendRequest) -> OCRBackendResult:
        frame_errors = frame.validate()
        if frame_errors:
            requested = str(backend_id or "auto").strip().lower() or "auto"
            return OCRBackendResult(
                ok=False,
                backend_id=requested,
                detail=f"{OCR_ERROR_INVALID_FRAME}: {'; '.join(frame_errors)}",
                raw={
                    "error_code": OCR_ERROR_INVALID_FRAME,
                    "frame": frame.manifest(),
                    "registry_contract": OCR_HOST_BACKEND_ADAPTER_CONTRACT,
                },
            )
        adapter, status = self.resolve(backend_id)
        if adapter is None or not status.available:
            return OCRBackendResult(
                ok=False,
                backend_id=status.backend_id,
                detail=f"{OCR_ERROR_UNAVAILABLE}: {status.detail}",
                raw={"error_code": OCR_ERROR_UNAVAILABLE, "backend_status": status.to_dict(), "registry": self.manifest()},
            )
        result = adapter.recognize(frame, request)
        result.backend_id = str(result.backend_id or status.backend_id)
        result.raw = dict(result.raw or {})
        result.raw.setdefault("backend_status", status.to_dict())
        result.raw.setdefault("registry_contract", OCR_HOST_BACKEND_ADAPTER_CONTRACT)
        return result

    def manifest(self) -> dict[str, Any]:
        statuses = self.statuses()
        available = [item for item in statuses if item.available]
        tesseract = next((item for item in statuses if item.backend_id == "tesseract_cli"), None)
        rapidocr = next((item for item in statuses if item.backend_id == "rapidocr"), None)
        tesseract_languages = tuple(tesseract.languages) if tesseract is not None else ()
        rapidocr_ready = bool(rapidocr and rapidocr.available)
        return {
            "schema_version": OCR_BACKEND_REGISTRY_SCHEMA,
            "contract": OCR_HOST_BACKEND_ADAPTER_CONTRACT,
            "environment_contract": OCR_ENVIRONMENT_READINESS_CONTRACT,
            "language_selector_contract": OCR_LANGUAGE_SELECTOR_CONTRACT,
            "backends": [item.to_dict() for item in statuses],
            "available_backends": [item.backend_id for item in available],
            "default_resolution_order": ["rapidocr", "tesseract_cli"],
            "language_presets": language_preset_manifest(),
            "recommended_environment_languages": list(OCR_RECOMMENDED_ENVIRONMENT_LANGUAGES),
            "english_ready": rapidocr_ready or "eng" in tesseract_languages,
            "simplified_chinese_ready": rapidocr_ready or "chi_sim" in tesseract_languages,
            "english_simplified_chinese_ready": rapidocr_ready or all(
                item in tesseract_languages for item in OCR_RECOMMENDED_ENVIRONMENT_LANGUAGES
            ),
            "project_local_tessdata_dir": str(Path(__file__).resolve().parents[2] / "ocr_env" / "tessdata"),
            "setup_script": "setup_ocr_environment.bat",
            "default_on": False,
            "persistent_task": False,
        }


__all__ = [
    "OCR_HOST_BACKEND_ADAPTER_CONTRACT",
    "OCR_BACKEND_REGISTRY_SCHEMA",
    "OCR_IMAGE_FRAME_SCHEMA",
    "OCR_BACKEND_STATUS_SCHEMA",
    "OCR_ERROR_UNAVAILABLE",
    "OCR_ERROR_INVALID_FRAME",
    "OCR_ERROR_TIMEOUT",
    "OCR_ERROR_EXECUTION",
    "OCR_ERROR_PARSE",
    "OCRImageFrame",
    "OCRBackendStatus",
    "OCRBackendAdapter",
    "TesseractCliOCRAdapter",
    "RapidOCROnnxAdapter",
    "OCRBackendRegistry",
]
