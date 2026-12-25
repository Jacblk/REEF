"""Bounded, read-only runtime observations for service status views."""

from concurrent.futures import ThreadPoolExecutor, TimeoutError
import sqlite3
import threading
import time


class GuestObservations:
    """Share at most one pending read per member across status refreshes.

    Results can decorate one later status view. Admission and stop always
    check the original process independently.
    """

    def __init__(self, core):
        self._core = core
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="reef-guest-observation")
        self._lock = threading.Lock()
        self._reads = {}

    def close(self):
        self._pool.shutdown(wait=True, cancel_futures=True)
        self._reads.clear()

    def forget(self, member):
        with self._lock:
            future = self._reads.pop(member, None)
            if future is not None:
                future.cancel()

    def _observe(self, member):
        try:
            reply = self._core.execute("habitats", "read", {"member_id": member})
            if reply["status"] == "known":
                habitat = reply["result"]["habitat"]
                return habitat["state"], habitat.get("start_id"), time.monotonic()
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
            pass
        return None, None, time.monotonic()

    def stopped(self, deadline):
        def verified(allocation):
            state, _ = self.read(allocation.member_id, deadline, expected_start=allocation.start_id)
            return state == "stopped" if state in {"running", "stopped"} else None
        return verified

    def read(self, member, deadline, *, expected_start=None):
        with self._lock:
            # Bound pending reads even if a client walks every inventory page.
            for key, item in list(self._reads.items()):
                if item.done() and (item.cancelled() or item.exception()
                                    or time.monotonic() - item.result()[2] > 10):
                    self._reads.pop(key)
            future = self._reads.get(member)
            if future is None:
                if len(self._reads) >= 64:
                    return "unknown", "pending"
                future = self._pool.submit(self._observe, member)
                self._reads[member] = future
        try:
            state, start_id, _ = future.result(timeout=max(0, deadline - time.monotonic()))
        except TimeoutError:
            return "unknown", "pending"
        except Exception:
            state, start_id = None, None
        with self._lock:
            if self._reads.get(member) is not future:
                return "unknown", "pending"
            if expected_start is None:
                self._reads.pop(member)
            elif start_id != expected_start:
                return "unknown", "unavailable"
        return (state, "observed") if state else ("unavailable", "unavailable")
