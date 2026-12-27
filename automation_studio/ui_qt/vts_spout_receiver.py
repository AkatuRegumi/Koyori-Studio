"""Read VTube Studio's premultiplied RGBA Spout2 stream for the desktop pet."""

from threading import Event, Thread
from time import monotonic, sleep

import numpy as np
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QImage


def _spout_module():
    try:
        import SpoutGL
    except ImportError as exc:
        raise RuntimeError("无法加载 SpoutGL 0.1.2，请检查 Windows 桌宠依赖。") from exc
    return SpoutGL


def list_spout_senders() -> list[str]:
    return _spout_module().SpoutReceiver().getSenderList()


def _frame_image(
    buffer: bytearray, width: int, height: int, target_height: int, crop: tuple[int, int] | None,
) -> tuple[QImage, tuple[int, int] | None]:
    pixels = np.frombuffer(buffer, dtype=np.uint8).reshape(height, width, 4)
    if width > height and crop is None:
        columns = np.flatnonzero((pixels[::4, :, 3] > 8).any(axis=0))
        if columns.size:
            first, last = int(columns[0]), int(columns[-1]) + 1
            crop_width = min(width, max(height, last - first + round(.35 * height)))
            left = min(max(0, round((first + last - crop_width) / 2)), width - crop_width)
            crop = left, crop_width
    if crop is not None:
        left, crop_width = crop
        pixels = np.ascontiguousarray(pixels[:, left:left + crop_width])
        width = crop_width
    image = QImage(pixels.data, width, height, 4 * width, QImage.Format.Format_RGBA8888_Premultiplied)
    if target_height == height:
        return image.copy(), crop
    return image.scaledToHeight(target_height, Qt.SmoothTransformation), crop


class VtsSpoutReceiver(QObject):
    frame_ready = Signal(QImage)
    status_changed = Signal(str, str)

    def __init__(self, sender_name: str, target_height: int, parent=None):
        super().__init__(parent)
        self.sender_name = sender_name
        self.target_height = target_height
        self._stop = Event()
        self._thread: Thread | None = None
        self._status = ("off", "未启用")

    def start(self) -> None:
        self._stop.clear()
        self._thread = Thread(target=self._run, name="koyori-vts-spout", daemon=True)
        self._thread.start()

    def stop(self, *, timeout_s: float = 2.0) -> None:
        if self._thread is not None:
            self._stop.set()
            self._thread.join(timeout=max(0.1, float(timeout_s)))
            self._thread = None
        self._set_status("off", "未启用")

    def _set_status(self, code: str, detail: str) -> None:
        status = code, detail
        if status != self._status:
            self._status = status
            self.status_changed.emit(*status)

    def _run(self) -> None:
        try:
            spout = _spout_module()
            receiver = spout.SpoutReceiver()
            try:
                if not receiver.createOpenGL() or not receiver.isGLDXReady():
                    raise RuntimeError("无法初始化 Spout2 的 OpenGL / DirectX 共享。")
                self._receive(receiver, spout)
            finally:
                receiver.releaseReceiver()
                receiver.closeOpenGL()
        except (OSError, RuntimeError) as exc:
            self._set_status("error", str(exc))

    def _receive(self, receiver, spout) -> None:
        self._set_status("waiting", "等待 Spout2 发送端")
        sender = self.sender_name
        if sender:
            receiver.setReceiverName(sender)
        buffer = bytearray()
        width = height = 0
        crop = last_frame_at = None
        next_sender_check = 0.0
        while not self._stop.is_set():
            now = monotonic()
            if not self.sender_name and now >= next_sender_check:
                names = receiver.getSenderList()
                preferred = "VTubeStudioSpout" if "VTubeStudioSpout" in names else next(
                    (name for name in names if "vtube" in name.lower()), "",
                )
                if preferred != sender:
                    receiver.setReceiverName(preferred)
                    sender = preferred
                    crop = None
                next_sender_check = now + 1.0

            received = receiver.receiveImage(buffer or None, spout.enums.GL_RGBA, False, 0)
            if receiver.isUpdated():
                width, height = receiver.getSenderWidth(), receiver.getSenderHeight()
                buffer = bytearray(width * height * 4)
                crop = None
            elif (received and buffer and receiver.isFrameNew() and not spout.helpers.isBufferEmpty(buffer)):
                image, crop = _frame_image(buffer, width, height, self.target_height, crop)
                # SpoutGL 0.1.2 binds getSenderName() to width; use the bound name or active sender.
                source_name = sender or receiver.getActiveSender()
                detail = f"接收中 · {source_name} ({width}×{height})" if source_name else f"接收中 · {width}×{height}"
                self._set_status("receiving", detail)
                self.frame_ready.emit(image)
                last_frame_at = now
            if last_frame_at is not None and now - last_frame_at >= 1.5:
                self._set_status("waiting", "Spout2 已断流，等待画面")
                last_frame_at = None
                crop = None
            remaining = 1 / 60 - (monotonic() - now)
            if remaining > 0 and not self._stop.is_set():
                # Python 3.11 time.sleep uses high-res Windows timers (~59 FPS),
                # whereas Event.wait quantizes to 15.6 ms ticks (~21-32 FPS).
                sleep(remaining)
