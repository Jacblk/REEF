"""Per-turn shadow-Git workspace snapshots and conflict-aware rollback.

Adapted from microsoft/FreeHand (src/freehand/snapshots.py), MIT License,
Copyright (c) Microsoft Corporation. See THIRD_PARTY_NOTICES.md.

Security and durability hardening for REEF:
- Keeps a private shadow Git directory outside the workspace (never touches the
  project's own ``.git``, index, or branches) and borrows committed objects via
  ``objects/info/alternates``.
- Explicitly disables ``core.fsmonitor`` so an untrusted workspace's ``.git/config``
  cannot execute arbitrary hooks/commands during ``rev-parse``.
- Uses ``safe_directory`` on session/store/work directories, owner-private
  ``0o700``/``0o600`` metadata storage, atomic index writes, and strict JSON
  parsing (rejecting duplicate keys and non-finite constants).
- Refuses to snapshot directly in ``$HOME`` or ``/`` and refuses to overwrite
  nested Git repositories on restore.
"""

from __future__ import annotations

import contextlib
import difflib
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import threading
import time
from typing import Any
from uuid import uuid4

from reef._foundation import safe_directory


TIMEOUT_S = 30
MAX_FILE_BYTES = 1024 * 1024
ALWAYS_LEFT_OUT = (
    "node_modules/", ".venv/", "venv/", "__pycache__/", "*.pyc",
    ".mypy_cache/", ".pytest_cache/", ".ruff_cache/", ".tox/", ".DS_Store",
)
GIT = ("git", "-c", "core.fsmonitor=false", "-c", "core.quotePath=false")
IDENTITY = ("-c", "user.name=reef-snapshots", "-c", "user.email=reef-snapshots@localhost", "-c", "commit.gpgsign=false")


class SnapshotError(Exception):
    pass


class SnapshotConflict(SnapshotError):
    """External edits overlapped the same lines changed by a turn; nothing was restored."""

    def __init__(self, paths: list[str]) -> None:
        self.paths = list(paths)
        shown = ", ".join(paths[:10]) + (f" and {len(paths) - 10} more" if len(paths) > 10 else "")
        noun = "them" if len(paths) > 1 else "it"
        super().__init__(
            f"{shown} changed after the turn edited {noun}, in the same places. "
            "Nothing was restored, so those changes are kept."
        )


def _strict_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"Duplicate JSON key: {key}")
        out[key] = value
    return out


def _reject_nonfinite(value: str) -> Any:
    raise ValueError(f"Non-finite JSON constant: {value}")


def _strict_loads(text: str) -> Any:
    return json.loads(text, object_pairs_hook=_strict_object, parse_constant=_reject_nonfinite)


def _ensure_private_dir(path: Path) -> Path:
    path = Path(path).absolute()
    if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
        raise PermissionError("Redirected snapshot directory is not allowed")
    if not path.exists():
        safe_directory(path.parent)
        path.mkdir(mode=0o700)
    resolved = safe_directory(path)
    if os.name == "posix" and (stat.S_IMODE(resolved.lstat().st_mode) & 0o077):
        os.chmod(resolved, 0o700)
    return resolved


def _atomic_write_private(path: Path, data: bytes) -> None:
    parent = safe_directory(path.parent)
    if path.is_symlink():
        raise PermissionError(f"Symlink snapshot metadata is not allowed: {path.name}")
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


def _clean_git_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def _status(now: Any, result: Any) -> str:
    return "D" if now is None else "A" if result is None else "M"


def _counts(old: bytes, new: bytes) -> tuple[int, int]:
    added = deleted = 0
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(
        None, old.splitlines(), new.splitlines(), autojunk=False
    ).get_opcodes():
        if op in ("replace", "delete"):
            deleted += i2 - i1
        if op in ("replace", "insert"):
            added += j2 - j1
    return added, deleted


def _literal(path: str) -> str:
    out = "".join("\\" + ch if ch in "*?[]\\!#" else ch for ch in path)
    return out[:-1] + "\\ " if out.endswith(" ") else out


class WorkspaceSnapshots:
    """Private shadow-Git checkpoint store for one session working in *workdir*."""

    def __init__(
        self,
        session_dir: Path,
        workdir: Path,
        *,
        store_dir: Path | None = None,
        max_file_bytes: int = MAX_FILE_BYTES,
    ) -> None:
        if type(max_file_bytes) is not int or max_file_bytes <= 0:
            raise ValueError("max_file_bytes must be a positive integer")
        self.session_dir = _ensure_private_dir(Path(session_dir))
        self.workdir = safe_directory(Path(workdir))
        if store_dir is not None:
            key = hashlib.sha256(str(self.workdir).encode("utf-8")).hexdigest()[:16]
            store_root = _ensure_private_dir(Path(store_dir))
            self.git_dir = store_root / f"{self.workdir.name or 'root'}-{key}"
        else:
            self.git_dir = self.session_dir / "snapshots.git"
        self.index = self.session_dir / "snapshots.json"
        self.max_file_bytes = max_file_bytes
        self.disabled: str | None = None
        self.overwritten: tuple[str, list[str]] | None = None
        self.left_out: int = 0
        self.lock = threading.RLock()
        self._held = 0

        home = Path.home().resolve()
        if self.workdir in (home, Path("/")):
            self.disabled = f"snapshots are disabled when working directly in {self.workdir}"

    @contextlib.contextmanager
    def _locked(self) -> Any:
        with self.lock:
            if self._held:
                self._held += 1
                try:
                    yield
                finally:
                    self._held -= 1
                return
            _ensure_private_dir(self.git_dir)
            lock_path = self.git_dir / "reef.lock"
            flags = os.O_RDWR | os.O_CREAT
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            fd = os.open(lock_path, flags, 0o600)
            with os.fdopen(fd, "a+") as handle:
                try:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX)
                except (ImportError, OSError):
                    pass
                self._held = 1
                try:
                    yield
                finally:
                    self._held = 0

    def _git(self, *args: str, check: bool = True) -> str:
        env = _clean_git_env()
        try:
            with self._locked():
                out = subprocess.run(
                    [*GIT, f"--git-dir={self.git_dir}", f"--work-tree={self.workdir}", *IDENTITY, *args],
                    cwd=self.workdir,
                    capture_output=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=TIMEOUT_S,
                    env=env,
                )
        except FileNotFoundError:
            raise SnapshotError("git is not installed") from None
        except subprocess.TimeoutExpired:
            raise SnapshotError(f"snapshot took longer than {TIMEOUT_S}s") from None
        if check and out.returncode != 0:
            raise SnapshotError((out.stderr or out.stdout).strip()[:500])
        return out.stdout

    def entries(self) -> list[dict[str, Any]]:
        if not self.index.exists() and not self.index.is_symlink():
            return []
        if self.index.is_symlink():
            raise SnapshotError("Symlink snapshots.json is not allowed")
        try:
            parsed = _strict_loads(self.index.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SnapshotError(f"Invalid snapshots.json: {exc}") from None
        if not isinstance(parsed, list) or not all(isinstance(item, dict) for item in parsed):
            raise SnapshotError("Invalid snapshots.json: expected a list of entries")
        return parsed

    def _save(self, entries: list[dict[str, Any]]) -> None:
        raw = (json.dumps(entries, indent=1, allow_nan=False) + "\n").encode("utf-8")
        _atomic_write_private(self.index, raw)

    def _borrow_objects(self) -> None:
        env = _clean_git_env()
        try:
            out = subprocess.run(
                [*GIT, "rev-parse", "--git-common-dir"],
                cwd=self.workdir,
                capture_output=True,
                text=True,
                timeout=TIMEOUT_S,
                env=env,
            )
        except (OSError, subprocess.SubprocessError):
            return
        common = out.stdout.strip() if out.returncode == 0 else ""
        objects = (self.workdir / common).resolve() / "objects" if common else None
        if objects and objects.is_dir() and objects.resolve() != (self.git_dir / "objects").resolve():
            (self.git_dir / "objects" / "info").mkdir(parents=True, exist_ok=True)
            (self.git_dir / "objects" / "info" / "alternates").write_text(str(objects) + "\n", encoding="utf-8")

    def _has_commit(self, path: str) -> bool:
        env = _clean_git_env()
        try:
            return (
                subprocess.run(
                    [*GIT, "rev-parse", "--verify", "-q", "HEAD"],
                    cwd=self.workdir / path,
                    capture_output=True,
                    timeout=TIMEOUT_S,
                    env=env,
                ).returncode
                == 0
            )
        except (OSError, subprocess.SubprocessError):
            return False

    def _leave_out_large(self) -> list[str]:
        big: list[str] = []
        nested: list[str] = []
        for path in self._git("ls-files", "--others", "--exclude-standard", "-z").split("\0"):
            if path.endswith("/"):
                nested.append(path)
                continue
            try:
                if path and (self.workdir / path).stat().st_size > self.max_file_bytes:
                    big.append(path)
            except OSError:
                continue
        if big:
            with open(self.git_dir / "info" / "exclude", "a", encoding="utf-8") as handle:
                handle.write("".join("/" + _literal(p) + "\n" for p in big))
        self.left_out += len(big)
        return nested

    def _commit(self, message: str) -> str:
        with self._locked():
            if not (self.git_dir / "HEAD").exists():
                self._git("init", "-q")
                (self.git_dir / "info").mkdir(exist_ok=True)
                with open(self.git_dir / "info" / "exclude", "a", encoding="utf-8") as handle:
                    handle.write("\n".join(ALWAYS_LEFT_OUT) + "\n")
                (self.git_dir / "workdir").write_text(str(self.workdir) + "\n", encoding="utf-8")
                self._borrow_objects()
            unborn = [p for p in self._leave_out_large() if not self._has_commit(p)]
            self._git("add", "-A", "--", ".", *(f":(exclude,literal){p.rstrip('/')}" for p in unborn))
            self._git("commit", "-q", "--allow-empty", "--no-verify", "-m", message)
            return self._git("rev-parse", "HEAD").strip()

    def checkpoint(self, label: str) -> str | None:
        """Record workspace state before a turn and return the shadow commit hash."""
        if self.disabled:
            return None
        try:
            commit = self._commit(f"before: {label[:200]}")
        except SnapshotError as exc:
            self.disabled = f"snapshots disabled for this session: {exc}"
            return None
        entries = self.entries()
        entries.append({
            "commit": commit,
            "label": label[:200],
            "time": time.time(),
            "owner": self.session_dir.name,
        })
        self._save(entries)
        return commit

    def finish(self, commit: str, end: str | None = None) -> str:
        """Record the turn-end boundary commit for *commit*."""
        with self._locked():
            end_commit = end or self._commit("after turn")
            entries = self.entries()
            for entry in entries:
                if entry["commit"] == commit:
                    entry.update(end=end_commit, end_time=time.time())
            self._save(entries)
            return end_commit

    @staticmethod
    def _pairs(out: str) -> list[tuple[str, str]]:
        parts = [p for p in out.split("\0") if p]
        return [(parts[i], parts[i + 1]) for i in range(0, len(parts) - 1, 2)]

    def _tree(self, commit: str, paths: list[str]) -> dict[str, tuple[str, str]]:
        wanted, found = set(paths), {}
        for i in range(0, len(paths), 200):
            for row in self._git("ls-tree", "-r", "-z", "--full-tree", commit, "--", *paths[i:i + 200]).split("\0"):
                meta, _, path = row.partition("\t")
                if path in wanted:
                    mode, _, oid = meta.split(" ")
                    found[path] = (mode, oid)
        return found

    def _blob(self, oid: str) -> bytes:
        out = subprocess.run(
            [*GIT, f"--git-dir={self.git_dir}", "cat-file", "blob", oid],
            capture_output=True,
            timeout=TIMEOUT_S,
            env=_clean_git_env(),
        )
        if out.returncode != 0:
            raise SnapshotError(out.stderr.decode("utf-8", "replace").strip()[:500])
        return out.stdout

    def _text(self, version: Any) -> bytes | None:
        if isinstance(version, tuple):
            version = self._blob(version[1]) if version[0] in ("100644", "100755") else None
        return version if isinstance(version, bytes) and b"\0" not in version else None

    def _merge(self, ours: Any, base: Any, theirs: Any) -> bytes | None:
        texts = [self._text(v) for v in (ours, base, theirs)]
        if any(t is None for t in texts):
            return None
        with tempfile.TemporaryDirectory(prefix="reef-merge-") as tmp:
            names: list[str] = []
            for name, data in zip(("current", "turn-end", "turn-start"), texts):
                assert data is not None
                (Path(tmp) / name).write_bytes(data)
                names.append(str(Path(tmp) / name))
            try:
                out = subprocess.run([*GIT, "merge-file", "-p", *names], capture_output=True, timeout=TIMEOUT_S)
            except (OSError, subprocess.SubprocessError):
                return None
        return out.stdout if out.returncode == 0 else None

    def plan(self, entries: list[dict[str, Any]]) -> tuple[str, list[tuple[str, str, Any, str]]] | None:
        """Compute a safe per-file revert plan preserving non-overlapping external edits."""
        if not entries or not all(e.get("end") for e in entries):
            return None
        first = entries[0]
        now = self._commit("before safe restore")
        owned = sorted({
            p
            for e in entries
            for _, p in self._pairs(self._git("diff", "--name-status", "--no-renames", "-z", e["commit"], e["end"]))
        })
        trees = {c: self._tree(c, owned) for c in {now, *(e[k] for e in entries for k in ("commit", "end"))}}
        out: list[tuple[str, str, Any, str]] = []
        for path in owned:
            result: Any = trees[now].get(path)
            how, source = "restore", now
            for entry in reversed(entries):
                before, after = trees[entry["commit"]].get(path), trees[entry["end"]].get(path)
                if before == after:
                    continue
                if result == after:
                    result, source = before, entry["commit"]
                    continue
                merged = self._merge(result, after, before)
                if merged is None:
                    how, source = "conflict", first["commit"]
                    result = trees[source].get(path)
                    break
                result, how = merged, "kept"
            unchanged = result == trees[now].get(path) or (
                isinstance(result, bytes) and result == self._text(trees[now].get(path))
            )
            if not unchanged:
                out.append((path, how, result, source))
        return now, out

    def changes_since(self, commit: str) -> list[tuple[str, str]]:
        now = self._commit("now")
        out = self._git("diff", "--name-status", "--no-renames", "-z", commit, now)
        return self._pairs(out)

    def diff(
        self,
        commit: str,
        to: str | None = None,
        *,
        max_chars: int = 400_000,
        path: str = "",
        paths: list[str] | None = None,
    ) -> dict[str, Any]:
        spec = ["--", path] if path else ["--", *(f":(literal){p}" for p in paths)] if paths else []
        with self._locked():
            target = to or self._commit("now")
            status = dict(
                reversed(pair)
                for pair in self._pairs(self._git("diff", "--name-status", "--no-renames", "-z", commit, target, *spec))
            )
            files: list[dict[str, Any]] = []
            for row in self._git("diff", "--numstat", "--no-renames", "-z", commit, target, *spec).split("\0"):
                added, _, rest = row.partition("\t")
                deleted, _, fpath = rest.partition("\t")
                if fpath:
                    files.append({
                        "path": fpath,
                        "status": status.get(fpath, "M"),
                        "binary": added == "-",
                        "added": int(added) if added.isdigit() else 0,
                        "deleted": int(deleted) if deleted.isdigit() else 0,
                    })
            patch = (
                self._git("diff", "--no-renames", "--no-color", "--no-ext-diff", "--unified=3", commit, target, *spec)
                if max_chars
                else ""
            )
        cut = len(patch) > max_chars
        return {"commit": commit, "to": target, "files": files, "patch": patch[:max_chars], "cut": cut}

    def preview_restore_to(self, commit: str) -> list[dict[str, Any]]:
        with self._locked():
            entries = self.entries()
            at = next((i for i, e in enumerate(entries) if e["commit"] == commit), len(entries))
            planned = self.plan(entries[at:])
            if planned is None:
                raise SnapshotError("These checkpoints have no recorded turn end.")
            now, steps = planned
            current = self._tree(now, [path for path, *_ in steps])
            self._check_restore([(_status(current.get(path), result), path) for path, _, result, _ in steps])
            stats: dict[str, dict[str, Any]] = {}
            for source in {source for _, _, result, source in steps if not isinstance(result, bytes)}:
                paths = [path for path, _, result, s in steps if s == source and not isinstance(result, bytes)]
                stats.update({f["path"]: f for f in self.diff(now, source, max_chars=0, paths=paths)["files"]})
            files: list[dict[str, Any]] = []
            for path, how, result, _ in steps:
                row: dict[str, Any] = {
                    "path": path,
                    "status": _status(current.get(path), result),
                    "kept": how == "kept",
                    "conflict": how == "conflict",
                    "binary": False,
                    "added": 0,
                    "deleted": 0,
                }
                if isinstance(result, bytes):
                    old = self._text(current.get(path)) or b""
                    row["added"], row["deleted"] = _counts(old, result)
                elif path in stats:
                    row.update({k: stats[path][k] for k in ("binary", "added", "deleted")})
                files.append(row)
            return files

    def undo(
        self,
        *,
        require_end: bool = False,
        force: bool = False,
    ) -> tuple[dict[str, Any], list[tuple[str, str]]] | None:
        """Revert the most recent checkpointed turn and pop its index entry."""
        entries = self.entries()
        if not entries:
            return None
        last = entries[-1]
        with self._locked():
            planned = self.plan([last])
            if require_end and planned is None:
                raise SnapshotError("This checkpoint has no recorded turn end.")
            changes = self._restore(last["commit"]) if planned is None else self._apply(*planned, force=force)
            self._save(entries[:-1])
        return last, changes

    def restore_to(
        self,
        commit: str,
        *,
        require_end: bool = False,
        force: bool = False,
    ) -> list[tuple[str, str]]:
        """Revert all turns from *commit* onward and drop those checkpoints."""
        with self._locked():
            entries = self.entries()
            at = next((i for i, e in enumerate(entries) if e["commit"] == commit), len(entries))
            planned = self.plan(entries[at:])
            if require_end and planned is None:
                raise SnapshotError("These checkpoints have no recorded turn end.")
            changes = self._restore(commit) if planned is None else self._apply(*planned, force=force)
            self._save(entries[:at])
        return changes

    def restore_paths(self, commit: str, paths: list[str]) -> list[tuple[str, str]]:
        wanted = set(paths)
        with self._locked():
            return self._restore(commit, [c for c in self.changes_since(commit) if c[1] in wanted])

    def _apply(self, now: str, steps: list[tuple[str, str, Any, str]], *, force: bool = False) -> list[tuple[str, str]]:
        conflicts = [path for path, how, _, _ in steps if how == "conflict"]
        if conflicts and not force:
            raise SnapshotConflict(conflicts)
        current = self._tree(now, [path for path, *_ in steps])
        changes = [(_status(current.get(path), result), path) for path, _, result, _ in steps]
        self._check_restore(changes)
        by_source: dict[str, list[str]] = {}
        for path, _, result, source in steps:
            if result is None:
                self._remove(path)
            elif isinstance(result, bytes):
                self._clear_dir(path)
                (self.workdir / path).parent.mkdir(parents=True, exist_ok=True)
                (self.workdir / path).write_bytes(result)
            else:
                self._clear_dir(path)
                by_source.setdefault(source, []).append(path)
        for source, paths in by_source.items():
            for i in range(0, len(paths), 200):
                self._git("checkout", source, "--", *paths[i:i + 200])
        self.overwritten = (now, conflicts) if conflicts else None
        return changes

    def _check_restore(self, changes: list[tuple[str, str]]) -> None:
        def check(directory: Path) -> None:
            try:
                (directory / ".git").lstat()
            except (FileNotFoundError, NotADirectoryError):
                return
            rel = directory.relative_to(self.workdir).as_posix()
            raise SnapshotError(
                f"Cannot restore files: nested Git repository at {rel}. No files were changed."
            )

        def unreadable(error: OSError) -> None:
            raise error

        checked: set[Path] = set()
        try:
            for _, path in changes:
                target = self.workdir / path
                for parent in target.parents:
                    if parent == self.workdir or parent in checked:
                        break
                    check(parent)
                    checked.add(parent)
                if target.is_dir() and not target.is_symlink():
                    for directory, _, _ in os.walk(target, onerror=unreadable, followlinks=False):
                        check(Path(directory))
        except OSError as exc:
            raise SnapshotError(f"Cannot check restore paths: {exc}. No files were changed.") from None

    def _remove(self, path: str) -> None:
        target = self.workdir / path
        try:
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            else:
                target.unlink()
        except FileNotFoundError:
            pass
        parent = target.parent
        while parent != self.workdir and parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent

    def _clear_dir(self, path: str) -> None:
        target = self.workdir / path
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)

    def _restore(self, commit: str, changes: list[tuple[str, str]] | None = None) -> list[tuple[str, str]]:
        if changes is None:
            changes = self.changes_since(commit)
        self._check_restore(changes)
        to_checkout: list[str] = []
        for status, path in changes:
            if status == "A":
                self._remove(path)
            else:
                self._clear_dir(path)
                to_checkout.append(path)
        for i in range(0, len(to_checkout), 200):
            self._git("checkout", commit, "--", *to_checkout[i:i + 200])
        return changes
