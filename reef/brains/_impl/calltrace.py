"""Content-addressed incremental model-call trace stored outside the working tree.

Adapted from microsoft/FreeHand (src/freehand/runtime/calltrace.py), MIT License,
Copyright (c) Microsoft Corporation. See THIRD_PARTY_NOTICES.md.

Design:
- ``blobs.jsonl`` stores each unique JSON value once, keyed by its SHA-256 digest.
- ``requests.jsonl`` stores request frames and prefix-deduplicated item hash lists
  (``keep`` + ``add``), plus ``response``, ``edit``, and ``note`` records.
- Stored beside (never inside) the member's editable working directory so removed
  context is not re-read from the trace.

Hardened for REEF:
- Enforces ``safe_directory`` checks, owner-private ``0o700``/``0o600`` modes,
  and symlink refusal on trace files.
- Uses strict JSON decoding (no duplicate keys, no NaN/Infinity) while tolerating
  a single crash-truncated trailing line during replay.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import time
from typing import Any, Iterator

from reef._foundation import safe_directory


HOLE = "<items>"


def trace_dir(root: Path) -> Path:
    """Return the sibling trace directory for a session rooted at *root*."""
    root = Path(root)
    if root.parent.name == "sessions":
        return root.parent.parent / "trace" / root.name
    return root.parent / f".{root.name}.trace"


def _encode_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _sha256(text: str | bytes) -> str:
    data = text.encode("utf-8") if isinstance(text, str) else text
    return hashlib.sha256(data).hexdigest()


def _strict_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"Duplicate JSON key: {key}")
        out[key] = value
    return out


def _reject_nonfinite(value: str) -> Any:
    raise ValueError(f"Non-finite JSON constant: {value}")


def _strict_loads(line: str) -> Any:
    return json.loads(line, object_pairs_hook=_strict_object, parse_constant=_reject_nonfinite)


def _ensure_private_dir(path: Path) -> Path:
    path = Path(path).absolute()
    if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
        raise PermissionError("Redirected trace directory is not allowed")
    if not path.exists():
        safe_directory(path.parent)
        path.mkdir(mode=0o700)
    resolved = safe_directory(path)
    if os.name == "posix":
        mode = stat.S_IMODE(resolved.lstat().st_mode)
        if mode & 0o077:
            os.chmod(resolved, 0o700)
    return resolved


def _verify_private_file(path: Path) -> None:
    if path.is_symlink():
        raise PermissionError(f"Symlink is not allowed: {path.name}")
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode):
        raise PermissionError(f"Expected regular file: {path.name}")
    if os.name == "posix" and (st.st_uid != os.geteuid() or (stat.S_IMODE(st.st_mode) & 0o077)):
        raise PermissionError(f"Trace file must be owner-private: {path.name}")


def _append_private(path: Path, line: str) -> None:
    if path.exists() or path.is_symlink():
        _verify_private_file(path)
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    try:
        with os.fdopen(fd, "a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()
    except BaseException:
        raise


def mark_cache_points(items: list[Any], points: list[int] | None) -> list[Any]:
    """Return *items* with an ephemeral prompt-cache marker on each index in *points*."""
    if not points:
        return items
    out = list(items)
    for idx in points:
        item = dict(out[idx])
        content = list(item["content"])
        content[-1] = {**content[-1], "cache_control": {"type": "ephemeral"}}
        item["content"] = content
        out[idx] = item
    return out


def _read_lines(path: Path) -> Iterator[dict[str, Any]]:
    if not path.exists() and not path.is_symlink():
        return
    _verify_private_file(path)
    raw_lines = path.read_text(encoding="utf-8").splitlines()
    last_index = len(raw_lines) - 1
    for idx, line in enumerate(raw_lines):
        if not line.strip():
            continue
        try:
            record = _strict_loads(line)
        except json.JSONDecodeError:
            # Tolerate a single crash-truncated trailing line.
            if idx == last_index:
                continue
            raise
        if not isinstance(record, dict):
            raise ValueError("Trace record must be a JSON object")
        yield record


class Trace:
    """Append-only content-addressed trace writer for model calls and context edits."""

    def __init__(self, directory: Path) -> None:
        self.dir = _ensure_private_dir(Path(directory))
        self.blobs = self.dir / "blobs.jsonl"
        self.requests = self.dir / "requests.jsonl"
        self.seen: set[str] = set()
        self.n: int = 0
        self.last: list[str] = []

        for rec in _read_lines(self.blobs):
            digest = rec.get("h")
            if isinstance(digest, str):
                self.seen.add(digest)
        for rec in _read_lines(self.requests):
            if rec.get("kind") == "request":
                self.n = int(rec["n"])
                self.last = self.last[:rec["keep"]] + list(rec["add"])

    def put(self, value: Any) -> str:
        """Store *value* once in ``blobs.jsonl`` and return its SHA-256 digest."""
        text = _encode_json(value)
        digest = _sha256(text)
        if digest not in self.seen:
            _append_private(self.blobs, f'{{"h":"{digest}","v":{text}}}\n')
            self.seen.add(digest)
        return digest

    def request(
        self,
        body: dict[str, Any],
        key: str,
        turn: int,
        cache_points: list[int] | None = None,
    ) -> int:
        """Record a request about to be sent and return its sequence number."""
        raw_items = body.get(key) or []
        hashes = [self.put(item) for item in raw_items]
        keep = 0
        while keep < min(len(hashes), len(self.last)) and hashes[keep] == self.last[keep]:
            keep += 1
        sent = (
            {**body, key: mark_cache_points(raw_items, cache_points)}
            if cache_points
            else body
        )
        encoded = _encode_json(sent).encode("utf-8")
        self.n += 1
        record: dict[str, Any] = {
            "n": self.n,
            "kind": "request",
            "ts": round(time.time(), 3),
            "turn": turn,
            "frame": self.put({k: HOLE if k == key else v for k, v in body.items()}),
            "key": key,
            "keep": keep,
            "add": hashes[keep:],
            "items": len(hashes),
            "sha": _sha256(encoded),
            "bytes": len(encoded),
        }
        if cache_points:
            record["cache_points"] = list(cache_points)
        self._write(record)
        self.last = hashes
        return self.n

    def response(self, n: int, ok: bool, **fields: Any) -> None:
        """Record the outcome of request *n*, deduplicating any list under ``output``."""
        payload = dict(fields)
        if isinstance(payload.get("output"), list):
            payload["output"] = [self.put(item) for item in payload["output"]]
        self._write({"n": n, "kind": "response", "ts": round(time.time(), 3), "ok": bool(ok), **payload})

    def note(self, n: int | None, kind: str, **fields: Any) -> None:
        """Record an auxiliary event (e.g. reasoning summary or refusal) tied to request *n*."""
        self._write({"n": n, "kind": kind, "ts": round(time.time(), 3), **fields})

    def edit(
        self,
        turn: int,
        when: str,
        old: list[dict[str, Any]],
        new: list[dict[str, Any]],
    ) -> None:
        """Record a working-context edit as content-addressed removed/added/after hashes."""
        before = [self.put(item) for item in old]
        after = [self.put(item) for item in new]
        in_before, in_after = set(before), set(after)
        self._write({
            "kind": "edit",
            "ts": round(time.time(), 3),
            "turn": turn,
            "when": when,
            "removed": [h for h in before if h not in in_after],
            "added": [h for h in after if h not in in_before],
            "after": after,
        })

    def _write(self, record: dict[str, Any]) -> None:
        _append_private(self.requests, _encode_json(record) + "\n")


class Reader:
    """Reconstruct exact sent requests, responses, and context edits from a trace directory."""

    def __init__(self, directory: Path) -> None:
        d = safe_directory(Path(directory))
        self.blobs: dict[str, Any] = {rec["h"]: rec["v"] for rec in _read_lines(d / "blobs.jsonl")}
        self.requests: dict[int, dict[str, Any]] = {}
        self.responses: dict[int, list[dict[str, Any]]] = {}
        self.edits: list[dict[str, Any]] = []
        self.notes: list[dict[str, Any]] = []
        last: list[str] = []
        for rec in _read_lines(d / "requests.jsonl"):
            kind = rec.get("kind")
            if kind == "request":
                last = last[:rec["keep"]] + list(rec["add"])
                rec["list"] = last
                self.requests[int(rec["n"])] = rec
            elif kind == "edit":
                self.edits.append(rec)
            elif kind == "response":
                self.responses.setdefault(int(rec["n"]), []).append(rec)
            else:
                self.notes.append(rec)

    def body(self, n: int) -> dict[str, Any]:
        """Reconstruct request *n* exactly as sent."""
        rec = self.requests[n]
        frame = dict(self.blobs[rec["frame"]])
        items = [self.blobs[h] for h in rec["list"]]
        frame[rec["key"]] = mark_cache_points(items, rec.get("cache_points"))
        return frame

    def check(self, n: int) -> bool:
        """Verify that reconstructed request *n* matches its recorded SHA-256."""
        encoded = _encode_json(self.body(n)).encode("utf-8")
        return _sha256(encoded) == self.requests[n]["sha"]

    def output(self, n: int) -> list[Any] | None:
        """Return reconstructed output items for the first successful response to request *n*."""
        for rec in self.responses.get(n, []):
            if rec.get("ok") and isinstance(rec.get("output"), list):
                return [self.blobs[h] for h in rec["output"]]
        return None
