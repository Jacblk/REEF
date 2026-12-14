"""Verified, segmented records for custody events and anti-republication evidence.

The caller serializes writers on the repository. Each new event commits to
all earlier events and to the untouched legacy files in name order. A separate
tip detects missing segments. This is local integrity, not an external fence.
"""

import re

from reef._foundation import canonical, digest, safe_directory
from .accounts import identifier
from .recovery_io import _append, _json, _private, _read, _replace, _sync, _write


SEGMENT_ROWS = 256
ROW_BYTES = 8192


class Journal:
    def __init__(self, parent, kind, validate):
        self.directory = parent / kind
        self.tip = parent / (kind + ".head")
        self.validate = validate
        self.records = {}
        self.sequence = 0
        self.previous = digest(["reef-custody-journal-v1", kind])
        self._load()

    def _accept(self, entry):
        if type(entry) is not dict:
            raise ValueError("Invalid custody journal entry")
        operation = identifier(entry.get("operation_id"))
        self.validate(entry)
        prior = self.records.get(operation)
        if prior is not None:
            if (prior.get("state") != "unknown" or entry.get("state") != "complete"
                    or any(entry.get(k) != v for k, v in prior.items()
                           if k not in {"state", "reason", "capacity_freed", "bytes_reclaimed"})):
                raise ValueError("Conflicting custody journal operation")
        self.records[operation] = entry

    def _head(self):
        return {"sequence": self.sequence, "digest": self.previous}

    def _load(self):
        if not self.directory.exists() and not self.directory.is_symlink():
            if self.tip.exists() or self.tip.is_symlink():
                raise ValueError("Missing custody journal")
            return
        _private(safe_directory(self.directory), directory=True)
        segments = []
        for path in sorted(self.directory.iterdir()):
            if re.fullmatch(r"[0-9a-f]{32}\.json", path.name):
                entry = _json(_read(path, ROW_BYTES))
                self._accept(entry)
                if path.stem != entry["operation_id"]:
                    raise ValueError("Changed legacy custody identity")
                self.previous = digest([self.previous, entry])
            elif re.fullmatch(r"[0-9]{8,}\.jsonl", path.name):
                segments.append(path)
            else:
                raise ValueError("Unexpected custody journal entry")
        for path in sorted(segments, key=lambda p: int(p.stem)):
            if path != self._segment() or self.sequence % SEGMENT_ROWS:
                raise ValueError("Missing custody journal segment")
            data = _read(path, ROW_BYTES * SEGMENT_ROWS)
            if not data.endswith(b"\n") or data.count(b"\n") > SEGMENT_ROWS:
                raise ValueError("Partial custody journal segment")
            for line in data.splitlines():
                event = _json(line)
                if (len(line) >= ROW_BYTES or type(event) is not dict or set(event) != {"sequence", "digest", "entry"}
                        or canonical(event) != canonical({**self._head(), "entry": event["entry"]})):
                    raise ValueError("Broken custody journal chain")
                self._accept(event["entry"])
                self.previous = digest(event)
                self.sequence += 1
        if segments or self.tip.exists() or self.tip.is_symlink():
            if canonical(_json(_read(self.tip, 1024))) != canonical(self._head()):
                raise ValueError("Unconfirmed custody journal tip")

    def _segment(self):
        return self.directory / f"{self.sequence // SEGMENT_ROWS:08d}.jsonl"

    def append(self, record):
        self._accept(record)
        self.directory.mkdir(mode=0o700, exist_ok=True)
        _private(safe_directory(self.directory), directory=True)
        event = {**self._head(), "entry": record}
        line = (canonical(event) + "\n").encode("ascii")
        if len(line) > ROW_BYTES:
            raise ValueError("Invalid custody event size")
        if self.sequence % SEGMENT_ROWS:
            _append(self._segment(), line)
        else:
            _write(self._segment(), line)
            _sync(self.directory)
        self.previous = digest(event)
        self.sequence += 1
        _replace(self.tip, (canonical(self._head()) + "\n").encode("ascii"))
