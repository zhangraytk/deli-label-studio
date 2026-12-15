from __future__ import annotations

from collections import deque
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
from time import monotonic

from . import core
from analysis.q1a_ss_capture import density_command

PrintRaster = bytes | Callable[[int], bytes]


class PrintQueue:
    """Serialize Bluetooth work while the bridge continues to handle editing."""

    RECONNECT_INTERVAL = 0.5
    FD01_INITIAL_DELAY = 1.0
    FD01_RETRY_PENALTY = 0.5
    READY_ATTEMPTS = 3
    ACTIVE_PHASES = ("preparing", "sending", "waiting", "cancelling")

    def __init__(self) -> None:
        self._lock = Lock()
        self._jobs: deque[tuple[str, int, PrintRaster, int]] = deque()
        self._phase = "idle"
        self._total = 0
        self._confirmed = 0
        self._unconfirmed = 0
        self._cancelled = 0
        self._remaining_in_job = 0
        self._in_flight = False
        self._cancel_requested = Event()
        self._message = ""
        self._next_attempt = 0.0
        self._fd01_delay: float | None = None

    def enqueue(self, target: str, count: int, png: PrintRaster, *, density: int = 1) -> None:
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 99:
            raise ValueError("打印份数必须是 1 到 99 的整数")
        if not isinstance(target, str) or not target.strip():
            raise ValueError("请先选择打印机")
        density_command(density)
        with self._lock:
            if self._phase == "cancelling":
                raise RuntimeError("打印队列正在取消，请等待当前任务结束")
            self._jobs.append((target, count, png, density))
            if self._phase in self.ACTIVE_PHASES:
                self._total += count
                return
            self._phase = "preparing"
            self._total = count
            self._confirmed = 0
            self._unconfirmed = 0
            self._cancelled = 0
            self._cancel_requested.clear()
            self._message = ""
            Thread(target=self._run, name="deli-print", daemon=True).start()

    def cancel(self) -> None:
        with self._lock:
            if self._phase not in self.ACTIVE_PHASES:
                return
            self._cancel_requested.set()
            self._phase = "cancelling"
            self._discard_unsent()

    def _discard_unsent(self) -> None:
        """Account for abandoned copies with the queue lock held."""
        self._cancelled += sum(count for _, count, _, _ in self._jobs)
        self._cancelled += self._remaining_in_job - int(self._in_flight)
        self._jobs.clear()
        self._remaining_in_job = int(self._in_flight)

    def _complete_copy(self, confirmed: bool) -> None:
        """Record a transport result with the queue lock held."""
        self._confirmed += int(confirmed)
        self._unconfirmed += int(not confirmed)
        self._remaining_in_job -= 1
        self._in_flight = False

    def status(self) -> dict:
        with self._lock:
            active = self._phase in self.ACTIVE_PHASES
            return {
                "phase": self._phase,
                "total": self._total,
                "confirmed": self._confirmed,
                "unconfirmed": self._unconfirmed,
                "cancelled": self._cancelled,
                "queued": (
                    sum(count for _, count, _, _ in self._jobs) + self._remaining_in_job
                    - int(self._remaining_in_job > 0)
                ) if active else 0,
                "message": self._message,
            }

    def _run(self) -> None:
        try:
            while True:
                with self._lock:
                    if self._cancel_requested.is_set():
                        self._phase = "cancelled"
                        return
                    if not self._jobs:
                        self._phase = "finished"
                        return
                    target, count, png, density = self._jobs.popleft()
                    self._remaining_in_job = count
                with TemporaryDirectory(prefix="deli-print-") as directory:
                    path = Path(directory) / "label.png"
                    if isinstance(png, bytes):
                        path.write_bytes(png)
                    for index in range(count):
                        with self._lock:
                            if self._cancel_requested.is_set():
                                break
                            self._phase = "preparing"
                        if callable(png):
                            path.write_bytes(png(index))
                        if self._print_copy(path, target, density=density) is None:
                            break
        except Exception as exc:
            with self._lock:
                # An exception during transport cannot prove that no paper printed.
                if self._in_flight:
                    self._complete_copy(False)
                self._discard_unsent()
                self._message = str(exc)
                self._phase = "cancelled" if self._cancel_requested.is_set() else "failed"

    def _print_copy(self, path: Path, target: str, *, density: int) -> bool | None:
        for _ in range(self.READY_ATTEMPTS):
            with self._lock:
                if self._cancel_requested.is_set():
                    return None
                self._phase = "waiting"
            # Give RFCOMM time to tear down, including between separate jobs.
            if self._cancel_requested.wait(max(0.0, self._next_attempt - monotonic())):
                return None
            with self._lock:
                if self._cancel_requested.is_set():
                    return None
                # This lock is the boundary between an unsent copy and an in-flight one.
                self._phase = "sending"
                self._in_flight = True
            try:
                result = core.print_image(path, address=target, channel=1, wait=8, send=True, density=density)
            except Exception as exc:
                self._fd01_delay = None
                self._next_attempt = monotonic() + self.RECONNECT_INTERVAL
                raise RuntimeError("传输中断，请检查实际出纸后再试") from exc

            # These exit codes guarantee the image stage was never reached.
            can_retry = result["transport_exit_code"] in (4, 7) and not result["transmitted"]
            if can_retry and self._fd01_delay is not None:
                self._fd01_delay += self.FD01_RETRY_PENALTY
            else:
                self._fd01_delay = self.FD01_INITIAL_DELAY if "FD01" in result["events"] else None
            delay = self.RECONNECT_INTERVAL if self._fd01_delay is None else self._fd01_delay
            self._next_attempt = monotonic() + delay

            with self._lock:
                if result["state"] == "acknowledged":
                    self._complete_copy(True)
                    return True
                if result.get("image_sent_with_fd01") and result["transport_exit_code"] == 8:
                    self._complete_copy(False)
                    return False
                if can_retry:
                    self._in_flight = False
                    if self._cancel_requested.is_set():
                        self._discard_unsent()
                        return None
                else:
                    if result["transport_exit_code"] in (2, 3) and not result["transmitted"]:
                        self._in_flight = False
                    else:
                        self._complete_copy(False)
                    raise RuntimeError("未收到打印确认，请检查实际出纸后再试")
        raise RuntimeError("打印机未响应连接或初始化，请检查蓝牙连接后再试")
