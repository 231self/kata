"""Cooperative stop checks for action threads and their subprocesses."""

import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

POLL_SECONDS = 0.25
_checker: ContextVar[Callable[[], bool] | None] = ContextVar(
    "run_stop_checker", default=None
)


class StopRequested(Exception):
    """The operator stopped this run."""


@contextmanager
def stop_checks(checker: Callable[[], bool]) -> Iterator[None]:
    token = _checker.set(checker)
    try:
        check_stop()
        yield
    finally:
        _checker.reset(token)


def check_stop() -> None:
    if (checker := _checker.get()) is not None and checker():
        raise StopRequested


def poll_timeout(remaining: float) -> float:
    return min(remaining, POLL_SECONDS) if _checker.get() is not None else remaining


def wait(job: subprocess.Popen[Any], timeout: float) -> int:
    if _checker.get() is None:
        return job.wait(timeout=timeout)
    deadline = time.monotonic() + timeout
    while True:
        check_stop()
        remaining = max(0.0, deadline - time.monotonic())
        try:
            return job.wait(timeout=poll_timeout(remaining))
        except subprocess.TimeoutExpired:
            if remaining <= POLL_SECONDS:
                raise


def communicate(job: subprocess.Popen[str], prompt: str, timeout: float) -> None:
    if _checker.get() is None:
        job.communicate(prompt, timeout=timeout)
        return
    deadline = time.monotonic() + timeout
    pending: str | None = prompt
    while True:
        check_stop()
        remaining = max(0.0, deadline - time.monotonic())
        try:
            job.communicate(pending, timeout=poll_timeout(remaining))
            return
        except subprocess.TimeoutExpired:
            if remaining <= POLL_SECONDS:
                raise
            pending = (
                None  # subprocess retains partially written input after a timeout.
            )
