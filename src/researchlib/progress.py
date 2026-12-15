"""Lightweight, thread-safe terminal progress indicator on stderr."""
from __future__ import annotations

import os
import sys
import threading
import time
import unicodedata
from typing import Callable, TextIO

ProgressCallback = Callable[[str], None]

_UNICODE_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
_ASCII_FRAMES = ("|", "/", "-", "\\")


def emit_progress(callback: ProgressCallback | None, message: str) -> None:
    if callback is not None:
        callback(message)


def _char_width(ch: str) -> int:
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in {"W", "F"} else 1


def _display_width(text: str) -> int:
    return sum(_char_width(ch) for ch in text)


def _truncate_display(text: str, max_cols: int) -> str:
    if max_cols <= 0:
        return ""
    if _display_width(text) <= max_cols:
        return text
    if max_cols == 1:
        return "…"
    out: list[str] = []
    used = 0
    limit = max_cols - 1  # reserve 1 column for "…"
    for ch in text:
        w = _char_width(ch)
        if used + w > limit:
            break
        out.append(ch)
        used += w
    return "".join(out) + "…"


def _terminal_columns(stream: TextIO) -> int:
    """Query the terminal width of the actual progress stream (e.g. stderr).

    Unlike shutil.get_terminal_size(), which only inspects stdout and falls back
    whenever stdout is redirected (e.g. `> refs.bib`), this inspects `stream`
    first so stderr progress never wraps on narrower terminals.
    """
    fds: list[int] = []
    for candidate in (stream, sys.stderr, sys.stdout, sys.stdin):
        try:
            fd = candidate.fileno()
        except (AttributeError, OSError, ValueError):
            continue
        if isinstance(fd, int) and fd >= 0 and fd not in fds:
            fds.append(fd)
    for fd in fds:
        try:
            cols = os.get_terminal_size(fd).columns
            if cols > 0:
                return cols
        except OSError:
            continue
    env_cols = os.getenv("COLUMNS", "").strip()
    if env_cols.isdigit() and int(env_cols) > 0:
        return int(env_cols)
    return 80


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
        self._last_cols = 0
        self._use_color = "NO_COLOR" not in os.environ
        encoding = (getattr(self._stream, "encoding", None) or "").lower()
        self._frames = _UNICODE_FRAMES if "utf" in encoding else _ASCII_FRAMES

    def update(self, message: str) -> None:
        if not self.enabled:
            return
        with self._lock:
            self._message = message
            self._render_locked()

    def _format_line(self, frame: str, message: str, elapsed: float, max_cols: int) -> str:
        timer = f" ({elapsed:.1f}s)"
        prefix = f"{frame} "
        full = f"{prefix}{message}{timer}"
        if _display_width(full) <= max_cols:
            return full
        budget = max_cols - _display_width(prefix) - _display_width(timer)
        if budget >= 4:
            return f"{prefix}{_truncate_display(message, budget)}{timer}"
        return _truncate_display(full, max_cols)

    def _render_locked(self) -> None:
        elapsed = max(0.0, self._monotonic() - self._start)
        frame = self._frames[self._frame_idx % len(self._frames)]
        width = max(20, _terminal_columns(self._stream))
        text = self._format_line(frame, self._message, elapsed, width - 1)
        cols = _display_width(text)
        try:
            if self._use_color:
                self._stream.write(f"\r\x1b[2K\x1b[36m{text}\x1b[0m")
            else:
                pad = " " * max(0, self._last_cols - cols)
                self._stream.write(f"\r{text}{pad}")
            self._stream.flush()
        except OSError:
            pass
        self._last_cols = cols

    def _clear_locked(self) -> None:
        if self._last_cols <= 0:
            return
        try:
            if self._use_color:
                self._stream.write("\r\x1b[2K")
            else:
                self._stream.write("\r" + " " * self._last_cols + "\r")
            self._stream.flush()
        except OSError:
            pass
        self._last_cols = 0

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
