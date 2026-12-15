"""Background device operations; JSON bridge remains available to the editor."""
from __future__ import annotations

from collections.abc import Callable
from threading import Lock, Thread
from typing import Any


class PrinterController:
    def __init__(self) -> None:
        self._lock = Lock()
        self._state: dict[str, Any] = {"phase": "idle", "target": "", "operation": "", "message": ""}

    def status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def start(self, target: str, operation: str, action: Callable[[], dict]) -> dict:
        with self._lock:
            if self._state["phase"] == "working":
                raise ValueError("打印机正忙，请等待当前操作完成")
            self._state = {"phase": "working", "target": target, "operation": operation, "message": ""}
            Thread(target=self._run, args=(action,), name="deli-device", daemon=True).start()
            return dict(self._state)

    def _run(self, action: Callable[[], dict]) -> None:
        try:
            result = action()
        except Exception as exc:
            with self._lock:
                self._state.update(phase="failed", message=str(exc))
        else:
            with self._lock:
                self._state.update(phase="finished", result=result)
