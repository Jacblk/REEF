"""Bound DNS, connection attempts, TLS, headers and streaming reads."""

import socket
import sqlite3
import threading
import time


def read_observer(callback, *args):
    """Recheck a transient SQLite reader collision once, never a handoff or POST."""
    try:
        return callback(*args)
    except sqlite3.OperationalError as error:
        code = getattr(error, "sqlite_errorcode", None)
        if code is None:
            if str(error) not in ("database is locked", "database table is locked"):
                raise
        elif code & 255 not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise
    return callback(*args)


class RequestClock:
    """One watchdog per attempt. The absolute deadline never moves on progress."""

    def __init__(self, timeout, attempt, interrupted):
        self.idle = attempt.policy.idle_seconds if attempt else None
        self.total = attempt.deadline if attempt else None
        self.deadline = self._bound(timeout)
        self.interrupted = interrupted
        self.expired = self.cancelled = False
        self.interruption_unavailable = False
        self.phase = "dns"
        self._socket = None
        self._changed = threading.Condition()
        self._finished = threading.Event()

    def _bound(self, seconds):
        when = time.monotonic() + seconds
        return min(when, self.total) if self.total is not None else when

    def remaining(self):
        remaining = self.deadline - time.monotonic()
        if self.expired or self.cancelled or remaining <= 0:
            raise TimeoutError("Request stopped")
        return remaining

    def track(self, current):
        with self._changed:
            self._socket = current
            self.remaining()
        return current

    def progress(self):
        with self._changed:
            self.remaining()
            if self.idle is not None:
                self.deadline = self._bound(self.idle)
                self._changed.notify()

    def _close(self):
        if self._socket is not None:
            try:
                self._socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self._socket.close()

    def _watch(self):
        with self._changed:
            while not self._finished.is_set():
                remaining = self.deadline - time.monotonic()
                if remaining <= 0:
                    self.expired = True
                    self._close()
                    return
                self._changed.wait(remaining)

    def check_interruption(self):
        if self.interrupted is None:
            return
        try:
            if not read_observer(self.interrupted):
                return
            unavailable = False
        except Exception:
            unavailable = True
        with self._changed:
            if not self._finished.is_set():
                self.interruption_unavailable |= unavailable
                self.cancelled = True
                self._close()
        raise InterruptedError()

    def _interrupt(self):
        while not self._finished.wait(.05):
            try:
                self.check_interruption()
            except InterruptedError:
                return

    def __enter__(self):
        threading.Thread(target=self._watch, daemon=True).start()
        if self.interrupted is not None:
            threading.Thread(target=self._interrupt, daemon=True).start()
        return self

    def __exit__(self, *exc):
        with self._changed:
            self._finished.set()
            self._changed.notify()
            self._close()
