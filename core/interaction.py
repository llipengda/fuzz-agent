"""Process-local UI boundary shared by terminal and web pipeline runners.

The default (None) delegates to the existing terminal implementation. A process
global is intentional: packet executor threads must see the same web adapter.
"""
from __future__ import annotations

from contextlib import contextmanager
from collections.abc import Generator
from typing import Protocol, TypeAlias

JSON: TypeAlias = None | bool | int | float | str | list['JSON'] | dict[str, 'JSON']


class PipelineStopped(BaseException):
    """Cooperative cancellation, never swallowed by ordinary repair handlers."""


class InteractionPort(Protocol):
    def emit(self, kind: str, payload: dict[str, JSON]) -> None: ...
    def request_input(self, kind: str, payload: dict[str, JSON]) -> JSON: ...
    def boundary(self, index: int) -> tuple[int, str]: ...
    def check_cancelled(self) -> None: ...
    def agent_instructions(self) -> str: ...


_port: InteractionPort | None = None


def get_interaction() -> InteractionPort | None:
    return _port


def report_progress(step: int, activity: str, percent: int | None = None) -> None:
    """Publish coarse, completed-work progress without exposing worker details."""
    if (port := get_interaction()) is not None:
        port.emit('progress', {'step': step, 'text': activity, 'percent': percent})


@contextmanager
def use_interaction(port: InteractionPort) -> Generator[None]:
    global _port
    previous, _port = _port, port
    try:
        yield
    finally:
        _port = previous
