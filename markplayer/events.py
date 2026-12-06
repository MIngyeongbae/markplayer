"""플레이어 안에서 일어난 일을 확장 기능에 알리는 통로."""
from __future__ import annotations

from typing import Callable


class EventHub:
    def __init__(self) -> None:
        self._subscribers: dict[str, list[Callable]] = {}

    def subscribe(self, name: str, callback: Callable) -> tuple[str, Callable]:
        self._subscribers.setdefault(name, []).append(callback)
        return name, callback

    def unsubscribe(self, token: tuple[str, Callable]) -> None:
        name, callback = token
        try:
            self._subscribers.get(name, []).remove(callback)
        except ValueError:
            pass

    def count(self, name: str) -> int:
        return len(self._subscribers.get(name, ()))

    def emit(self, name: str, *args) -> None:
        for callback in list(self._subscribers.get(name, ())):
            callback(*args)
