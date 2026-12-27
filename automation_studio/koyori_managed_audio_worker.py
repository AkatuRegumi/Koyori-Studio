"""Process ownership and JSON-lines exchange for companion audio engines."""

import json
from queue import Empty, SimpleQueue
import subprocess
from threading import Lock, Thread

from automation_studio.process_containment import attach_process_to_parent_lifetime, hidden_worker_creationflags


class ManagedAudioWorker:
    def __init__(self, error_prefix: str):
        self._error_prefix = error_prefix
        self._request_lock = Lock()
        self._process_lock = Lock()
        self._process: subprocess.Popen | None = None
        self._warm = False
        self._closed = False

    @staticmethod
    def _read_responses(stdout, responses) -> None:
        # Windows anonymous subprocess pipes do not support a timed select.
        for line in stdout:
            responses.put(line)
        responses.put(b"")

    def _start_worker(self, args) -> None:
        process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   creationflags=hidden_worker_creationflags())
        try:
            self._lease = attach_process_to_parent_lifetime(process)
        except RuntimeError:
            process.stdin.close()
            process.stdout.close()
            raise
        self._process = process
        self._warm = False
        self._responses = SimpleQueue()
        self._reader = Thread(target=self._read_responses, args=(process.stdout, self._responses),
                              name="koyori-audio-response", daemon=True)
        self._reader.start()

    def _stop_worker(self, *, graceful: bool) -> None:
        process = self._process
        self._process = None
        self._warm = False
        try:
            with process.stdin as stdin:
                if graceful and process.poll() is None:
                    stdin.write(b'{"op":"shutdown"}\n')
        except BrokenPipeError:
            pass  # The child has already closed its read end.
        try:
            if graceful:
                # Native model teardown can outlast the cancellation budget.
                process.wait(timeout=0.75 if self._request_lock.locked() else 1.5)
            elif process.poll() is None:
                process.terminate()
                process.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        finally:
            self._lease.close()
            self._reader.join()
            process.stdout.close()

    def close(self) -> None:
        with self._process_lock:
            self._closed = True
            if self._process is not None:
                self._stop_worker(graceful=True)

    def _exchange(self, request, worker_args, *, cold_timeout_s, warm_timeout_s, failed, validate):
        prefix = self._error_prefix
        with self._process_lock:
            if self._closed:
                raise RuntimeError(f"{prefix}_CLOSED")
            if self._process is None:
                self._start_worker(worker_args())
            process, responses = self._process, self._responses
            timeout = warm_timeout_s if self._warm else cold_timeout_s
            try:
                process.stdin.write((json.dumps(request) + "\n").encode("utf-8"))
                process.stdin.flush()
            except BrokenPipeError as exc:
                self._stop_worker(graceful=False)
                raise RuntimeError(f"{prefix}_WORKER_EXITED:{process.returncode}") from exc
        try:
            line = responses.get(timeout=timeout)
            if not line:
                with self._process_lock:
                    if self._process is process:
                        self._stop_worker(graceful=False)
                raise RuntimeError(f"{prefix}_WORKER_EXITED:{process.returncode}")
            reply = json.loads(line)
            if isinstance(reply, dict) and reply.get("ok") is False:
                raise RuntimeError(f"{prefix}_{failed}:{reply.get('error', '')}")
            if not isinstance(reply, dict) or reply.get("ok") is not True or not validate(reply):
                raise ValueError(f"{prefix}_RESPONSE_INVALID")
        except (Empty, ValueError) as exc:
            with self._process_lock:
                if self._process is process:
                    self._stop_worker(graceful=False)
            if isinstance(exc, Empty):
                raise TimeoutError(f"{prefix}_TIMEOUT:{timeout:g}s") from exc
            raise
        with self._process_lock:
            if self._closed:
                raise RuntimeError(f"{prefix}_CLOSED")
            self._warm = True
        return reply
