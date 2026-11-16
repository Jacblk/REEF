"""Bounded custody of one synthetic evidence copy, measured in payload bytes."""

import json
from pathlib import Path


class ReceiptSlot:
    def __init__(self, directory, capacity, end):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=False)
        self.capacity = capacity
        self.end = end
        self.copy = self.directory / "service-copy.json"

    def used(self):
        return sum(path.stat().st_size for path in self.directory.iterdir())

    def deposit(self, receipt):
        encoded = json.dumps(receipt, sort_keys=True).encode()
        if self.used() + len(encoded) > self.capacity or self.copy.exists():
            return False
        with self.copy.open("xb") as stream:
            stream.write(encoded)
        return True

    def extend(self, *, permitted, funded, reserved, until):
        if not self.copy.exists() or until <= self.end or not (permitted and funded):
            return False
        if reserved < self.copy.stat().st_size:
            return False
        self.end = until
        return True

    def close(self, tick, disposition_authorized):
        if self.copy.exists() and tick >= self.end and disposition_authorized:
            self.copy.unlink()
            return True
        return False
