# Automation Studio Environment Setup

The project must not depend on a `.venv` copied from another computer.

## One-click Windows setup

Double-click:

```text
setup_environment.bat
```

The bootstrap performs these steps:

1. Locates CPython 3.11.
2. If missing and `winget` is available, installs official Python 3.11 for the current user.
3. Creates the project-local `.venv`.
4. Installs exact versions from `requirements_qt.txt`.
5. Runs `pip check`.
6. Verifies required imports.
7. Verifies `python main.py version`.
8. Writes reports under `runs/latest/environment_bootstrap/`.

An existing valid Python 3.11 `.venv` is reused. An invalid environment is preserved as a timestamped `.venv.invalid-*` backup before a clean one is created.

## Command-line verification only

```powershell
& .\.venv\Scripts\python.exe tools\bootstrap_environment.py --verify-only
```

## Optional heavy backends

OCR and YOLO are intentionally excluded from the core bootstrap to avoid replacing CUDA/PyTorch or model-runtime packages unexpectedly.

```text
setup_ocr_environment.bat
```

YOLO/PyTorch should be installed through a separately reviewed GPU-specific environment step.
