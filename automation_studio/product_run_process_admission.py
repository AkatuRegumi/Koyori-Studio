from __future__ import annotations

"""Cross-process admission primitive for canonical product runs.

This module does not execute Blueprints and does not own RuntimePlan/Runner/Input.
It only provides one OS-backed non-blocking lease shared by normal product hosts
(Resident and standalone Blueprint Studio) so they cannot independently admit
concurrent canonical runs against the same desktop.
"""

from dataclasses import dataclass
import os
from pathlib import Path
from typing import BinaryIO

PRODUCT_RUN_PROCESS_ADMISSION_SCHEMA = "canonical_product_run_process_admission_v0_1"
PRODUCT_RUN_PROCESS_ADMISSION_CONTRACT = (
    "single_cross_process_os_lock_for_normal_product_canonical_run_admission_v0_1"
)
PRODUCT_RUN_PROCESS_ADMISSION_FILENAME = "canonical_product_run.admission.lock"
RESIDENT_STATE_DIR_ENV = "AUTOMATION_STUDIO_RESIDENT_STATE_DIR"
RESIDENT_STATE_DIR_NAME = "resident_state"


class ProductRunProcessAdmissionBusy(RuntimeError):
    pass


def default_product_run_process_admission_path(*, cwd: str | Path | None = None) -> Path:
    configured = str(os.environ.get(RESIDENT_STATE_DIR_ENV, "") or "").strip()
    if configured:
        root = Path(configured).expanduser().resolve(strict=False)
    else:
        root = (Path.cwd() if cwd is None else Path(cwd)).expanduser().resolve(strict=False)
        root = root / RESIDENT_STATE_DIR_NAME
    root.mkdir(parents=True, exist_ok=True)
    return root / PRODUCT_RUN_PROCESS_ADMISSION_FILENAME


@dataclass
class ProductRunProcessAdmissionLease:
    path: Path
    _handle: BinaryIO | None
    released: bool = False

    def release(self) -> None:
        handle = self._handle
        if self.released or handle is None:
            self.released = True
            self._handle = None
            return
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:
                import fcntl

                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            try:
                handle.close()
            finally:
                self._handle = None
                self.released = True


class ProductRunProcessAdmission:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = (
            default_product_run_process_admission_path()
            if path is None
            else Path(path).expanduser().resolve(strict=False)
        )

    def acquire(self) -> ProductRunProcessAdmissionLease:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+b")
        try:
            handle.seek(0, os.SEEK_END)
            if handle.tell() < 1:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError as exc:
                    raise ProductRunProcessAdmissionBusy(str(self.path)) from exc
            else:
                import fcntl

                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as exc:
                    raise ProductRunProcessAdmissionBusy(str(self.path)) from exc
        except Exception:
            handle.close()
            raise
        return ProductRunProcessAdmissionLease(path=self.path, _handle=handle)


__all__ = [
    "PRODUCT_RUN_PROCESS_ADMISSION_SCHEMA",
    "PRODUCT_RUN_PROCESS_ADMISSION_CONTRACT",
    "PRODUCT_RUN_PROCESS_ADMISSION_FILENAME",
    "ProductRunProcessAdmissionBusy",
    "ProductRunProcessAdmissionLease",
    "ProductRunProcessAdmission",
    "default_product_run_process_admission_path",
]
