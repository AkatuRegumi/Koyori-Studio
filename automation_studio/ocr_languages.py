from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

OCR_LANGUAGE_SELECTOR_CONTRACT = "ocr_language_selector_v0_1"
OCR_ENVIRONMENT_READINESS_CONTRACT = "ocr_environment_readiness_v0_1"


@dataclass(frozen=True)
class OCRLanguagePreset:
    value: str
    label: str
    required_languages: tuple[str, ...]
    description: str = ""


OCR_LANGUAGE_PRESETS: tuple[OCRLanguagePreset, ...] = (
    OCRLanguagePreset("eng", "英语（eng）", ("eng",), "Tesseract English traineddata；RapidOCR 使用内置中英模型。"),
    OCRLanguagePreset("chi_sim", "简体中文（chi_sim）", ("chi_sim",), "Tesseract 简体中文 traineddata。"),
    OCRLanguagePreset("eng+chi_sim", "英语 + 简体中文（eng+chi_sim）", ("eng", "chi_sim"), "推荐的中英混合界面识别组合。"),
    OCRLanguagePreset("chi_tra", "繁体中文（chi_tra）", ("chi_tra",), "Tesseract 繁体中文 traineddata。"),
    OCRLanguagePreset("eng+chi_tra", "英语 + 繁体中文（eng+chi_tra）", ("eng", "chi_tra"), "繁体中文与英文混合。"),
    OCRLanguagePreset("jpn", "日语（jpn）", ("jpn",), "Tesseract Japanese traineddata。"),
    OCRLanguagePreset("eng+jpn", "英语 + 日语（eng+jpn）", ("eng", "jpn"), "日英混合界面识别。"),
)

OCR_LANGUAGE_PRESET_VALUES: tuple[str, ...] = tuple(item.value for item in OCR_LANGUAGE_PRESETS)
OCR_RECOMMENDED_ENVIRONMENT_LANGUAGES: tuple[str, ...] = ("eng", "chi_sim")


def normalize_ocr_languages(value: Any, *, default: tuple[str, ...] = ("eng",)) -> tuple[str, ...]:
    if isinstance(value, (list, tuple, set)):
        raw = [str(item or "").strip() for item in value]
    else:
        text = str(value or "").replace(";", ",").replace("+", ",")
        raw = [item.strip() for item in text.split(",")]
    result: list[str] = []
    for item in raw:
        if item and item not in result:
            result.append(item)
    return tuple(result) or tuple(default)


def language_preset_manifest() -> list[dict[str, Any]]:
    return [
        {
            "value": item.value,
            "label": item.label,
            "required_languages": list(item.required_languages),
            "description": item.description,
        }
        for item in OCR_LANGUAGE_PRESETS
    ]


def missing_languages(required: Iterable[str], installed: Iterable[str]) -> tuple[str, ...]:
    available = {str(item).strip() for item in installed if str(item).strip()}
    return tuple(item for item in normalize_ocr_languages(tuple(required), default=()) if item not in available)


__all__ = [
    "OCR_LANGUAGE_SELECTOR_CONTRACT",
    "OCR_ENVIRONMENT_READINESS_CONTRACT",
    "OCRLanguagePreset",
    "OCR_LANGUAGE_PRESETS",
    "OCR_LANGUAGE_PRESET_VALUES",
    "OCR_RECOMMENDED_ENVIRONMENT_LANGUAGES",
    "normalize_ocr_languages",
    "language_preset_manifest",
    "missing_languages",
]
