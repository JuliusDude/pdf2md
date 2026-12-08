"""Cooperative controls shared by the desktop conversion workers."""
from multiprocessing import Event


class ConversionCancelled(Exception):
    pass


class ConversionControl:
    def __init__(self) -> None:
        self._ready = Event()
        self._ready.set()
        self._cancelled = Event()

    @property
    def paused(self) -> bool:
        return not self._ready.is_set()

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    def pause(self) -> None:
        self._ready.clear()

    def resume(self) -> None:
        self._ready.set()

    def cancel(self) -> None:
        self._cancelled.set()
        self.resume()

    def checkpoint(self) -> None:
        while not self._ready.wait():
            pass
        if self.cancelled:
            raise ConversionCancelled
