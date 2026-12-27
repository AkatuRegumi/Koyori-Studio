from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

OPENCV_UNICODE_IMAGE_IO_CONTRACT = "opencv_unicode_image_file_io_v0_1"


def decode_cv_image_file(
    path: str | Path,
    *,
    flags: int | None = None,
    cv2_module: Any | None = None,
    np_module: Any | None = None,
) -> Any | None:
    """Decode an image through Python file I/O so Windows Unicode paths remain intact.

    OpenCV's direct ``cv2.imread(str_path)`` path handling can depend on the
    process ANSI code page on Windows. Reading bytes with ``Path.read_bytes``
    and decoding them with ``cv2.imdecode`` avoids that filename conversion.
    """

    try:
        cv2 = cv2_module
        np = np_module
        if cv2 is None:
            import cv2 as cv2_import  # type: ignore

            cv2 = cv2_import
        if np is None:
            import numpy as np_import  # type: ignore

            np = np_import

        file_path = Path(path)
        if not file_path.is_file():
            return None
        raw = file_path.read_bytes()
        if not raw:
            return None
        buffer = np.frombuffer(raw, dtype=np.uint8)
        decode_flags = cv2.IMREAD_COLOR if flags is None else int(flags)
        return cv2.imdecode(buffer, decode_flags)
    except Exception:
        return None


def encode_cv_image_file(
    path: str | Path,
    image: Any,
    *,
    params: Iterable[int] | None = None,
    cv2_module: Any | None = None,
) -> bool:
    """Encode an image and write it through Python file I/O for Unicode paths."""

    try:
        cv2 = cv2_module
        if cv2 is None:
            import cv2 as cv2_import  # type: ignore

            cv2 = cv2_import

        file_path = Path(path)
        suffix = file_path.suffix or ".png"
        file_path.parent.mkdir(parents=True, exist_ok=True)
        ok, encoded = cv2.imencode(suffix, image, list(params or []))
        if not ok or encoded is None:
            return False
        file_path.write_bytes(bytes(encoded.tobytes()))
        return True
    except Exception:
        return False
