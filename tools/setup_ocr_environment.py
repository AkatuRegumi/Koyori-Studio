from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Iterable
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
TESSDATA_FAST_RAW = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/master/{language}.traineddata"
RECOMMENDED_LANGUAGES = ("eng", "chi_sim")


def _python_executable() -> str:
    candidate = ROOT / ".venv" / "Scripts" / "python.exe"
    return str(candidate) if candidate.is_file() else sys.executable


def _run(command: list[str]) -> int:
    print("\n> " + " ".join(command))
    return int(subprocess.call(command, cwd=str(ROOT)))


def install_rapidocr() -> int:
    print("\n[OCR] 安装 RapidOCR 中英环境到当前项目 .venv。")
    print("      只修改 Python 虚拟环境，不会开启 OCR Runtime 或真实输入权限。")
    return _run([_python_executable(), "-m", "pip", "install", "--upgrade", "rapidocr", "onnxruntime"])


def _download(url: str, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    request = Request(url, headers={"User-Agent": "Automation-Studio-OCR-Environment/0.1"})
    partial = destination.with_suffix(destination.suffix + ".part")
    with urlopen(request, timeout=120) as response, partial.open("wb") as output:
        total = int(response.headers.get("Content-Length", "0") or 0)
        copied = 0
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            output.write(chunk)
            copied += len(chunk)
            if total:
                print(f"  {destination.name}: {copied * 100 / total:5.1f}%", end="\r", flush=True)
    partial.replace(destination)
    print(f"  {destination.name}: OK ({destination.stat().st_size} bytes)          ")


def download_tessdata(languages: Iterable[str]) -> int:
    tessdata_dir = ROOT / "ocr_env" / "tessdata"
    selected = tuple(dict.fromkeys(str(item).strip() for item in languages if str(item).strip()))
    if not selected:
        selected = RECOMMENDED_LANGUAGES
    print(f"\n[OCR] 下载 Tesseract language data 到：{tessdata_dir}")
    print("      这是项目本地目录，不要求写入 Program Files。")
    try:
        for language in selected:
            destination = tessdata_dir / f"{language}.traineddata"
            if destination.is_file() and destination.stat().st_size > 1024:
                print(f"  {destination.name}: 已存在，跳过")
                continue
            _download(TESSDATA_FAST_RAW.format(language=language), destination)
    except Exception as exc:
        print(f"[ERROR] 下载失败：{type(exc).__name__}: {exc}")
        return 1
    readme = ROOT / "ocr_env" / "README.txt"
    readme.write_text(
        "Automation Studio project-local Tesseract language data.\n"
        "The application detects ocr_env/tessdata automatically.\n"
        "The Tesseract engine itself must still be installed or configured through "
        "AUTOMATION_STUDIO_TESSERACT_CMD.\n",
        encoding="utf-8",
    )
    return 0


def environment_manifest() -> dict:
    sys.path.insert(0, str(ROOT))
    try:
        from automation_studio.runtime_adapters import OCRBackendRegistry

        return OCRBackendRegistry().manifest()
    except Exception as exc:
        return {
            "available_backends": [],
            "english_ready": False,
            "simplified_chinese_ready": False,
            "english_simplified_chinese_ready": False,
            "error": f"{type(exc).__name__}: {exc}",
        }


def print_status() -> int:
    manifest = environment_manifest()
    print("\n=== Automation Studio OCR Environment ===")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    print("\nRecommended quick setup:")
    print("  1. RapidOCR: Chinese + English built-in model")
    print("  2. Optional Tesseract: project-local eng + chi_sim traineddata")
    return 0


def interactive() -> int:
    while True:
        print("\nAutomation Studio OCR 环境准备")
        print("1. 推荐：安装 RapidOCR 中英环境")
        print("2. 下载 Tesseract 英文 + 简体中文语言包")
        print("3. 同时执行 1 + 2")
        print("4. 查看当前环境状态")
        print("0. 退出")
        choice = input("请选择：").strip()
        if choice == "0":
            return 0
        if choice == "1":
            install_rapidocr()
        elif choice == "2":
            download_tessdata(RECOMMENDED_LANGUAGES)
        elif choice == "3":
            code = install_rapidocr()
            if code == 0:
                code = download_tessdata(RECOMMENDED_LANGUAGES)
            if code != 0:
                print("[WARN] 某一步未完成，请查看上方输出。")
        elif choice == "4":
            print_status()
        else:
            print("无法识别的选项。")


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare optional Automation Studio OCR host environments.")
    parser.add_argument("action", nargs="?", choices=("status", "install-rapidocr", "download-tessdata", "all"))
    parser.add_argument("--languages", nargs="*", default=list(RECOMMENDED_LANGUAGES))
    args = parser.parse_args()
    if args.action == "status":
        return print_status()
    if args.action == "install-rapidocr":
        return install_rapidocr()
    if args.action == "download-tessdata":
        return download_tessdata(args.languages)
    if args.action == "all":
        code = install_rapidocr()
        return code if code else download_tessdata(args.languages)
    return interactive()


if __name__ == "__main__":
    raise SystemExit(main())
