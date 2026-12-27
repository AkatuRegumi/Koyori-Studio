"""Run artifact locations and archive preferences shared by product surfaces."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


SETTINGS_SCHEMA = "automation_studio_run_storage_settings_v1"
SETTINGS_PATH_ENV = "AUTOMATION_STUDIO_RUN_STORAGE_SETTINGS_PATH"
RUNS_ROOT_ENV = "AUTOMATION_STUDIO_RUNS_ROOT"
RUN_OUTPUT_DIR_ENV = "AUTOMATION_STUDIO_RUN_OUTPUT_DIR"
_DEFAULT_RUNS_ROOT = Path(__file__).resolve().parents[1] / "runs"


def _absolute_directory(value: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute() or (path.exists() and not path.is_dir()):
        raise ValueError("运行日志根目录必须是绝对目录路径。")
    return path.resolve()


@dataclass(frozen=True)
class RunStorageSettings:
    runs_root: str = ""
    compress_canonical_evidence: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.runs_root, str) or type(self.compress_canonical_evidence) is not bool:
            raise ValueError("RUN_STORAGE_SETTINGS_INVALID")
        if self.runs_root:
            _absolute_directory(self.runs_root)


def run_storage_settings_path() -> Path:
    if override := os.environ.get(SETTINGS_PATH_ENV):
        return Path(override)
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share")
    return local / "AutomationStudio" / "run_storage_settings.json"


def load_run_storage_settings() -> RunStorageSettings:
    path = run_storage_settings_path()
    if not path.is_file():
        return RunStorageSettings()
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or raw.get("schema") != SETTINGS_SCHEMA:
        raise ValueError("RUN_STORAGE_SETTINGS_SCHEMA_INVALID")
    return RunStorageSettings(raw.get("runs_root", ""), raw.get("compress_canonical_evidence", True))


def save_run_storage_settings(settings: RunStorageSettings) -> None:
    path = run_storage_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
    try:
        temporary.write_text(json.dumps({"schema": SETTINGS_SCHEMA, **asdict(settings)}, ensure_ascii=False, indent=2)
                             + "\n", encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def resolve_runs_root(default_root: str | Path | None = None) -> Path:
    if root := os.environ.get(RUNS_ROOT_ENV) or load_run_storage_settings().runs_root:
        return _absolute_directory(root)
    return Path(default_root).resolve() if default_root is not None else _DEFAULT_RUNS_ROOT


def resolve_canonical_run_output_dir(default_runs_root: str | Path | None = None) -> Path:
    if override := os.environ.get(RUN_OUTPUT_DIR_ENV):
        return Path(override)
    return resolve_runs_root(default_runs_root) / "latest"
