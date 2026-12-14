"""Lightweight, thread-safe terminal progress indicator on stderr."""
from __future__ import annotations

import os
import shutil
import sys
import threading
import time
from typing import Callable, TextIO

ProgressCallback = Callable[[str], None]

_UNICODE_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
_ASCII_FRAMES = ("|", "/", "-", "\\")


def emit_progress(callback: ProgressCallback | None, message: str) -> None:
    if callback is not None:
        callback(message)


class TerminalProgress:
    """Single-line live spinner + elapsed timer rendered to stderr when interactive.

    Never writes to stdout, never activates when stderr is redirected (non-TTY),
    and clears its status line cleanly on exit or interruption.
    """

    def __init__(
        self,
        initial_message: str,
        *,
        enabled: bool | None = None,
        stream: TextIO | None = None,
        interval: float = 0.1,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._stream = stream if stream is not None else sys.stderr
        if enabled is None:
            is_tty = bool(getattr(self._stream, "isatty", lambda: False)())
            self.enabled = is_tty and os.getenv("RESEARCHLIB_NO_PROGRESS", "").strip().lower() not in {"1", "true", "yes"}
        else:
            self.enabled = enabled
        self._message = initial_message
        self._interval = max(interval, 0.02)
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._start = 0.0
        self._frame_idx = 0
        self._last_len = 0
        self._use_color = "NO_COLOR" not in os.environ
        encoding = (getattr(self._stream, "encoding", None) or "").lower()
        self._frames = _UNICODE_FRAMES if "utf" in encoding else _ASCII_FRAMES

    def update(self, message: str) -> None:
        if not self.enabled:
            return
        with self._lock:
            self._message = message
            self._render_locked()

    def _render_locked(self) -> None:
        elapsed = max(0.0, self._monotonic() - self._start)
        frame = self._frames[self._frame_idx % len(self._frames)]
        width = max(20, shutil.get_terminal_size(fallback=(100, 24)).columns)
        text = f"{frame} {self._message} ({elapsed:.1f}s)"
        if len(text) > width - 1:
            text = text[: max(1, width - 2)] + "…"
        pad = " " * max(0, self._last_len - len(text))
        self._last_len = len(text)
        prefix = "\x1b[36m" if self._use_color else ""
        suffix = "\x1b[0m" if self._use_color else ""
        try:
            self._stream.write(f"\r{prefix}{text}{suffix}{pad}")
            self._stream.flush()
        except OSError:
            pass

    def _clear_locked(self) -> None:
        if self._last_len <= 0:
            return
        try:
            if self._use_color:
                self._stream.write("\r\x1b[2K")
            else:
                self._stream.write("\r" + " " * self._last_len + "\r")
            self._stream.flush()
        except OSError:
            pass
        self._last_len = 0

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            with self._lock:
                self._frame_idx += 1
                self._render_locked()

    def __enter__(self) -> TerminalProgress:
        if not self.enabled:
            return self
        self._start = self._monotonic()
        with self._lock:
            self._render_locked()
        self._thread = threading.Thread(target=self._run, name="researchlib-progress", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if not self.enabled:
            return
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        with self._lock:
            self._clear_locked()
