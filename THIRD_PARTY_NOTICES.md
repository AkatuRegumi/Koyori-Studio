# Third-Party Notices & License Boundaries / 第三方开源组件声明

Koyori (Automation Studio) itself is licensed under the **Apache License, Version 2.0** (see [LICENSE](LICENSE)).

This repository distributes **source code only**. It does **not** bundle virtual environments, third-party binary wheels, commercial game assets, or pretrained AI model weights. When you install dependencies or connect optional external engines, each component remains governed by its own upstream license.

---

## 1. Core Runtime Dependencies (Installed via `requirements_qt.txt`)

| Package | License | Role in Koyori |
|---|---|---|
| **PySide6 / shiboken6** (Qt for Python) | **LGPL-3.0-only** (or GPL-2.0/3.0) | Desktop UI shell, Blueprint Studio canvas, and demo window. Dynamically imported unmodified from upstream wheels; compliant with LGPL-3.0 when distributed as source without modified Qt libraries. |
| **mss** | MIT | Cross-platform screen capture fallback. |
| **windows-capture** | MIT | Windows Graphics Capture (WGC) frame stream adapter. |
| **NumPy** | BSD-3-Clause | Numerical array processing for perception & spatial planning. |
| **opencv-python** | Apache-2.0 | Classic template matching & image processing primitives. |
| **[ONNX Runtime](https://github.com/microsoft/onnxruntime/blob/main/LICENSE)** | MIT | Local CPU inference for approved ONNX detectors. GPU providers require a matching runtime build. Model weights and their licenses are separate. |
| **Pillow** | HPND (MIT-CMU) | Image encoding, cropping, and thumbnail inspection. |
| **jsonschema** | MIT | Strict JSON Schema validation for contracts and external proposals. |
| **websockets** | BSD-3-Clause | Optional VTube Studio WebSocket protocol client. |
| **SpoutGL** (Windows only) | BSD-3-Clause | Optional GPU texture reception from Spout2 senders. |
| **pytest / pytest-xdist** | MIT | Automated test suite runner. |

---

## 2. Optional Extensions (NOT Installed by Default in Core)

These integrations are strictly optional, dynamically imported or isolated in separate subprocess environments, and carry distinct upstream licenses you must review if you choose to install them:

| Optional Manifest / Integration | Upstream Package(s) | Upstream License | Important Boundary Notice |
|---|---|---|---|
| **Optional Input Compatibility** (`requirements_input_optional.txt`) | `PyAutoGUI` (BSD) — *pulls transitive `PyMsgBox` & `MouseInfo`*, `pynput` | **Transitive GPLv3+** (`PyMsgBox`, `MouseInfo`), **LGPLv3** (`pynput`) | Koyori does **not** call `PyMsgBox` or `MouseInfo` directly and provides native Win32 `SendInput` keyboard and mouse backends without them. Install only if you explicitly want `pyautogui` or `pynput` compatibility backends. |
| **Isolated YOLO Training & Inference** (`requirements_training.txt`) | `ultralytics`, `ultralytics-thop`, `torch`, `torchvision`, `polars` | **AGPL-3.0** (`ultralytics` / `ultralytics-thop`), Apache-2.0/BSD (`torch`), MIT (`polars`) | Installed **only** into a separate `.venv-training` subprocess environment—never into core `.venv`. If you install or deploy Ultralytics YOLO, you must comply with **AGPL-3.0** or obtain a commercial license from Ultralytics. |
| **Optional MCP Server** (`requirements_mcp_adapter.txt`) | `mcp`, `pydantic`, `starlette`, `uvicorn` | MIT / BSD-3-Clause | Exposes Koyori's read-only introspection & proposal workflow to external MCP clients (`integration_workers/koyori_mcp_server.py`). |
| **Optional Video Decoding** (`requirements_video_optional.txt`) | `av` (PyAV) | BSD-3-Clause (wheels bundle **FFmpeg**, LGPL-2.1+ / GPL depending on build) | Optional replay video decoding only. |
| **Optional Local OCR** | `rapidocr` / `onnxruntime`, or user-installed Tesseract (`tessdata`) | Apache-2.0 (`rapidocr`, Tesseract `tessdata`), MIT (`onnxruntime`) | No OCR binaries or `tessdata` weights are bundled in the public source release. |
| **Optional Offline Speech / Vision / Avatar Engines** | `funasr` / SenseVoice, `cosyvoice`, `GPT-SoVITS`, `sam2`, VTube Studio, Ollama / OpenAI / DeepSeek APIs | MIT / Apache-2.0 / upstream model & service terms | Connected purely as user-supplied external tools, local model directories, or explicit-consent HTTP/WebSocket APIs. No model weights or third-party applications are included in this repository. |

---

## 3. Native C++ Capture Hosts (`native/`)

All source files under `native/` are original Apache-2.0 C++ sources that link **only** against standard Windows SDK, C++/WinRT, Direct3D 11, DXGI, DWM, and C++ Standard Library headers—no vendored third-party C/C++ libraries.

---

## 4. Original Character Artwork Exclusion (`docs/assets/`)

Original **Koyori (コヨリ)** character artwork and lineart under `docs/assets/` (`koyori_wip_jacket.png`, `koyori_wip_outfit.png`) are **© 2026 AkatuRegumi, All Rights Reserved** and are **not** licensed under Apache-2.0. See [docs/assets/ART_LICENSE.md](docs/assets/ART_LICENSE.md).
