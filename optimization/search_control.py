"""Cooperative progress, cancellation and time limits for optimizers."""

from collections.abc import Callable
from threading import Event
from time import monotonic


class SearchStopped(Exception):
    pass


def continue_search():
    """Default checkpoint for standalone geometry helpers."""


class SearchControl:
    def __init__(self, *, limit_seconds: float | None = None,
                 on_progress: Callable[[int, str], None] | None = None):
        self._stop = Event()
        self.start_timer(limit_seconds)
        self._on_progress = on_progress
        self.stop_reason = ""

    def start_timer(self, limit_seconds):
        self._deadline = None if limit_seconds is None else monotonic() + limit_seconds

    def cancel(self):
        self._stop.set()

    @property
    def cancelled(self):
        return self._stop.is_set()

    def checkpoint(self):
        if self.cancelled:
            self.stop_reason = "Расчёт отменён."
        elif self._deadline is not None and monotonic() >= self._deadline:
            self.stop_reason = "Истёк лимит времени."
        if self.stop_reason:
            raise SearchStopped

    def progress(self, percent, message):
        if self._on_progress is not None:
            self._on_progress(percent, message)
        self.checkpoint()
