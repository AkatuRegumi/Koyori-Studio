from __future__ import annotations

from pathlib import Path
import subprocess

from automation_studio.nodes import default_registry
from automation_studio.ocr_languages import (
    OCR_ENVIRONMENT_READINESS_CONTRACT,
    OCR_LANGUAGE_PRESETS,
    OCR_LANGUAGE_SELECTOR_CONTRACT,
    normalize_ocr_languages,
)
from automation_studio.runtime_adapters.ocr_backend_registry import (
    OCRBackendRegistry,
    TesseractCliOCRAdapter,
)

ROOT = Path(__file__).resolve().parents[1]


def test_ocr_language_param_is_a_stable_choice_selector() -> None:
    spec = default_registry().get("vision.ocr_read")
    assert spec is not None
    language = next(item for item in spec.params if item.name == "languages")
    assert language.param_type == "choice"
    assert language.default == "eng"
    assert "eng" in (language.choices or [])
    assert "chi_sim" in (language.choices or [])
    assert "eng+chi_sim" in (language.choices or [])
    assert normalize_ocr_languages("eng+chi_sim") == ("eng", "chi_sim")
    assert [item.value for item in OCR_LANGUAGE_PRESETS][:3] == ["eng", "chi_sim", "eng+chi_sim"]


def test_details_panel_uses_user_labels_but_stores_stable_language_codes() -> None:
    source = (ROOT / "automation_studio/ui_qt/panels/details_panel.py").read_text(encoding="utf-8")
    assert "OCR_LANGUAGE_PRESETS" in source
    assert 'if spec.name == "languages"' in source
    assert 'box.setProperty("value_from_data", True)' in source
    assert "自定义 / 历史值" in source


def test_tesseract_probe_reports_installed_languages_and_registry_readiness(monkeypatch, tmp_path: Path) -> None:
    tessdata = tmp_path / "tessdata"
    tessdata.mkdir()

    def fake_run(command, **kwargs):
        if "--version" in command:
            return subprocess.CompletedProcess(command, 0, stdout="tesseract 5.5.0\n", stderr="")
        if "--list-langs" in command:
            assert "--tessdata-dir" in command
            assert str(tessdata) in command
            return subprocess.CompletedProcess(
                command,
                0,
                stdout=f'List of available languages in "{tessdata}/" (2):\neng\nchi_sim\n',
                stderr="",
            )
        raise AssertionError(command)

    monkeypatch.setattr("automation_studio.runtime_adapters.ocr_backend_registry.subprocess.run", fake_run)
    adapter = TesseractCliOCRAdapter(executable="fake-tesseract", tessdata_dir=str(tessdata))
    status = adapter.probe()
    assert status.available is True
    assert status.languages == ("eng", "chi_sim")
    assert status.environment["missing_recommended_languages"] == []

    manifest = OCRBackendRegistry([adapter]).manifest()
    assert manifest["environment_contract"] == OCR_ENVIRONMENT_READINESS_CONTRACT
    assert manifest["language_selector_contract"] == OCR_LANGUAGE_SELECTOR_CONTRACT
    assert manifest["english_simplified_chinese_ready"] is True
    assert manifest["setup_script"] == "setup_ocr_environment.bat"


def test_runtime_debug_surface_exposes_environment_button_and_language_status() -> None:
    debug = (ROOT / "automation_studio/ui_qt/panels/runtime_debug_panel.py").read_text(encoding="utf-8")
    window = (ROOT / "automation_studio/ui_qt/main_window.py").read_text(encoding="utf-8")
    assert "OCREnvironmentReadinessButton" in debug
    assert "ocr_environment_requested = Signal()" in debug
    assert "english_simplified_chinese_ready" in debug
    assert "show_ocr_environment_readiness" in window
    assert "setup_ocr_environment.bat" in window


def test_optional_environment_bootstrap_files_are_present_and_bat_is_ascii_crlf() -> None:
    script = ROOT / "tools/setup_ocr_environment.py"
    bat = ROOT / "setup_ocr_environment.bat"
    assert script.is_file()
    assert bat.is_file()
    source = script.read_text(encoding="utf-8")
    assert '"rapidocr", "onnxruntime"' in source
    assert "tesseract-ocr/tessdata_fast" in source
    assert 'RECOMMENDED_LANGUAGES = ("eng", "chi_sim")' in source
    data = bat.read_bytes()
    assert data.startswith(b"@echo off\r\n")
    assert b"\xef\xbb\xbf" not in data
    assert b"\r\n" in data
    data.decode("ascii")


def test_rapidocr_adapter_accepts_modern_output_object() -> None:
    import cv2
    import numpy as np

    from automation_studio.runtime_adapters.ocr_backend_registry import OCRImageFrame, RapidOCROnnxAdapter
    from automation_studio.runtime_plan.ocr_runtime import OCRBackendRequest

    class Output:
        boxes = np.array([[[1, 1], [20, 1], [20, 10], [1, 10]]], dtype=np.float32)
        txts = ("中英 OCR",)
        scores = (0.93,)

    class Engine:
        def __call__(self, _image, *, unclip_ratio):
            assert unclip_ratio == 1.2
            return Output()

    adapter = RapidOCROnnxAdapter.__new__(RapidOCROnnxAdapter)
    adapter._engine = Engine()
    adapter._engine_type = "rapidocr"
    adapter._import_error = ""
    image = np.zeros((16, 32, 3), dtype=np.uint8)
    ok, encoded = cv2.imencode(".png", image)
    assert ok is True
    frame = OCRImageFrame(bytes(encoded), width=32, height=16, origin_x=100, origin_y=200)
    request = OCRBackendRequest(
        node_id="ocr",
        backend_id="rapidocr",
        languages=("eng", "chi_sim"),
        region={"x": 100, "y": 200, "width": 32, "height": 16},
        capture_source={},
        match_mode="non_empty",
        expected_text="",
        case_sensitive=False,
        min_confidence=0.0,
        max_chars=1024,
    )
    result = adapter.recognize(frame, request)
    assert result.ok is True
    assert result.text == "中英 OCR"
    assert result.raw["result_api"] == "rapidocr_output"
    assert result.boxes[0]["x"] == 101
    assert result.boxes[0]["y"] == 201
