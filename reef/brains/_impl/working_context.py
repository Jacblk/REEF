"""Self-editable ephemeral working-context projection with automatic rollback.

Adapted from microsoft/FreeHand (src/freehand/runtime/agent.py), MIT License,
Copyright (c) Microsoft Corporation. See THIRD_PARTY_NOTICES.md.

Scope and safety invariants for REEF:
- Manages an ephemeral working-context projection (``transcript.json``) that a
  model or operator may prune/reorganize between or mid-turn.
- Never replaces REEF's authoritative SQLite harness journal or long-term member
  memory (D02/H4 B36).
- Enforces ``safe_directory`` checks (rejects symlinks/non-canonical paths),
  owner-private ``0o700``/``0o600`` storage, strict JSON decoding (no duplicate
  keys, no NaN/Infinity), byte-size bounds, and atomic writes.
- An edited transcript becomes ``transcript.last_good.json`` only after the caller
  explicitly confirms provider acceptance via ``confirm_good()``.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import stat
from typing import Any
from uuid import uuid4

from reef._foundation import safe_directory


DEFAULT_MAX_TRANSCRIPT_BYTES = 16 * 1024 * 1024


def _strict_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"Duplicate JSON key: {key}")
        out[key] = value
    return out


def _reject_nonfinite(value: str) -> Any:
    raise ValueError(f"Non-finite JSON constant: {value}")


def _strict_loads(raw: bytes) -> Any:
    text = raw.decode("utf-8")
    return json.loads(text, object_pairs_hook=_strict_object, parse_constant=_reject_nonfinite)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _ensure_private_dir(path: Path) -> Path:
    path = Path(path).absolute()
    if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
        raise PermissionError("Redirected working-context directory is not allowed")
    if not path.exists():
        safe_directory(path.parent)
        path.mkdir(mode=0o700)
    resolved = safe_directory(path)
    if os.name == "posix":
        mode = stat.S_IMODE(resolved.lstat().st_mode)
        if mode & 0o077:
            os.chmod(resolved, 0o700)
    return resolved


def _verify_regular_file(path: Path) -> None:
    if path.is_symlink():
        raise PermissionError(f"Symlink is not allowed: {path.name}")
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode):
        raise PermissionError(f"Expected regular file: {path.name}")


def _atomic_write_private(path: Path, data: bytes) -> None:
    parent = safe_directory(path.parent)
    if path.exists() or path.is_symlink():
        _verify_regular_file(path)
    tmp = parent / f".{path.name}.{uuid4().hex}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(tmp, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _validate_items(data: Any) -> list[dict[str, Any]]:
    items = data["items"] if isinstance(data, dict) and "items" in data else data
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise ValueError('expected {"items": [{...}, ...]} or a JSON list of objects')
    return items


@dataclass(frozen=True)
class EditAdoption:
    """Result of checking ``transcript.json`` for external edits."""

    adopted: bool
    items: list[dict[str, Any]]
    old_items: list[dict[str, Any]]
    new_items: list[dict[str, Any]]
    tail_count: int
    bytes_before: int
    bytes_after: int
    error: str | None = None


class WorkingContextStore:
    """Manages an editable ``transcript.json`` and its ``.state/transcript.last_good.json``."""

    def __init__(self, directory: Path, *, max_bytes: int = DEFAULT_MAX_TRANSCRIPT_BYTES) -> None:
        if type(max_bytes) is not int or max_bytes <= 0:
            raise ValueError("max_bytes must be a positive integer")
        self.root = _ensure_private_dir(Path(directory))
        self.state_dir = _ensure_private_dir(self.root / ".state")
        self.transcript_path = self.root / "transcript.json"
        self.last_good_path = self.state_dir / "transcript.last_good.json"
        self.max_bytes = max_bytes

        self.transcript_sha: str | None = None
        self.saved_len: int = 0
        self.saved_bytes: int = 0
        self.edit_pending: bool = False
        self.edit_count: int = 0

    def _encode(self, items: list[dict[str, Any]]) -> bytes:
        raw = json.dumps({"items": items}, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8") + b"\n"
        if len(raw) > self.max_bytes:
            raise ValueError(f"Transcript exceeds max_bytes ({len(raw)} > {self.max_bytes})")
        return raw

    def save(self, items: list[dict[str, Any]], *, mark_good: bool = True) -> bytes:
        """Persist *items* to ``transcript.json``.

        Promotes to ``.state/transcript.last_good.json`` only when *mark_good* is
        True and no unconfirmed user/model edit is pending.
        """
        raw = self._encode(items)
        _atomic_write_private(self.transcript_path, raw)
        self.saved_bytes = len(raw)
        self.transcript_sha = _sha256(raw)
        self.saved_len = len(items)
        if mark_good and not self.edit_pending:
            _atomic_write_private(self.last_good_path, raw)
        return raw

    def adopt_if_edited(self, current_items: list[dict[str, Any]]) -> EditAdoption:
        """Check whether ``transcript.json`` changed on disk and adopt it if valid.

        Any items appended to *current_items* after ``saved_len`` (for example,
        outputs from the current in-progress turn) are preserved as a trailing
        suffix after the edited items. Invalid edits leave *current_items*
        untouched and report the validation error.
        """
        if not self.transcript_path.exists() and not self.transcript_path.is_symlink():
            return EditAdoption(
                adopted=False,
                items=copy.deepcopy(current_items),
                old_items=[],
                new_items=[],
                tail_count=0,
                bytes_before=self.saved_bytes,
                bytes_after=self.saved_bytes,
            )
        try:
            _verify_regular_file(self.transcript_path)
            size = self.transcript_path.lstat().st_size
            if size > self.max_bytes:
                raise ValueError(f"transcript.json exceeds max_bytes ({size} > {self.max_bytes})")
            raw = self.transcript_path.read_bytes()
        except (OSError, PermissionError, ValueError) as exc:
            return EditAdoption(
                adopted=False,
                items=copy.deepcopy(current_items),
                old_items=[],
                new_items=[],
                tail_count=0,
                bytes_before=self.saved_bytes,
                bytes_after=self.saved_bytes,
                error=str(exc),
            )

        digest = _sha256(raw)
        if digest == self.transcript_sha:
            return EditAdoption(
                adopted=False,
                items=copy.deepcopy(current_items),
                old_items=[],
                new_items=[],
                tail_count=0,
                bytes_before=self.saved_bytes,
                bytes_after=len(raw),
            )

        tail = copy.deepcopy(current_items[self.saved_len:])
        old_prefix = copy.deepcopy(current_items[:self.saved_len])
        bytes_before = self.saved_bytes
        try:
            parsed = _strict_loads(raw)
            edited = _validate_items(parsed)
        except (UnicodeDecodeError, ValueError) as exc:
            # Record hash so we do not repeatedly report the same broken file until it changes again.
            self.transcript_sha = digest
            return EditAdoption(
                adopted=False,
                items=copy.deepcopy(current_items),
                old_items=old_prefix,
                new_items=[],
                tail_count=len(tail),
                bytes_before=bytes_before,
                bytes_after=len(raw),
                error=str(exc),
            )

        combined = copy.deepcopy(edited) + tail
        self.transcript_sha = digest
        self.saved_bytes = len(raw)
        self.saved_len = len(edited)
        self.edit_pending = True
        self.edit_count += 1
        return EditAdoption(
            adopted=True,
            items=combined,
            old_items=old_prefix,
            new_items=copy.deepcopy(edited),
            tail_count=len(tail),
            bytes_before=bytes_before,
            bytes_after=len(raw),
        )

    def confirm_good(self, items: list[dict[str, Any]]) -> bytes:
        """Mark the current *items* accepted by the provider and update ``last_good``."""
        self.edit_pending = False
        return self.save(items, mark_good=True)

    def rollback(self) -> list[dict[str, Any]]:
        """Restore the last provider-accepted transcript from ``.state/transcript.last_good.json``."""
        if not self.last_good_path.exists() and not self.last_good_path.is_symlink():
            raise FileNotFoundError("No last-good transcript snapshot exists to roll back to")
        _verify_regular_file(self.last_good_path)
        size = self.last_good_path.lstat().st_size
        if size > self.max_bytes:
            raise ValueError(f"transcript.last_good.json exceeds max_bytes ({size} > {self.max_bytes})")
        raw = self.last_good_path.read_bytes()
        items = _validate_items(_strict_loads(raw))
        self.edit_pending = False
        _atomic_write_private(self.transcript_path, raw)
        self.transcript_sha = _sha256(raw)
        self.saved_bytes = len(raw)
        self.saved_len = len(items)
        return copy.deepcopy(items)
