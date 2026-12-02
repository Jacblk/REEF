"""Delegated file tools and an optional trusted environment process runner.

The adapter confines its own file commands. A runner must separately enforce
its filesystem, process, network, installation and resource grants: a working
directory is not a process sandbox. No host shell is provided by default.
"""

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat

from reef.capabilities.contracts import CommandSpec, Field, Outcome, json_copy


def _directory(value):
    path = Path(value).absolute()
    if (path.resolve(strict=True) != path or not path.is_dir() or path.is_symlink()
            or getattr(path, "is_junction", lambda: False)()):
        raise ValueError("Workspace and journal directories must be real directories")
    return path


def _private(path):
    _directory(path)
    if os.name == "posix":
        info = path.stat()
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError("Operation journal must be private to the embedding account")


class WorkspaceAdapter:
    """Bound file access; optional execution delegates only to a trusted runner.

    ``runner(command, *, cwd, timeout_seconds)`` must return ``exit_code``,
    ``stdout`` and ``stderr``. It owns process isolation and resource enforcement.
    The journal must be outside the writable workspace. The trusted embedding
    account protects both roots; this is not isolation from other local users.
    """

    name, version = "workspace", 1
    lookup_effects = ("original_workspace_operation_observation",)

    def __init__(self, context, root, *, journal_root, runner=None):
        self.context = context
        self.root, self.journal = _directory(root), _directory(journal_root)
        _private(self.journal)
        if self.journal == self.root or self.root in self.journal.parents:
            raise ValueError("Operation journal cannot be inside the writable workspace")
        if runner is not None and not callable(runner):
            raise ValueError("Runner must be a trusted delegated execution boundary")
        self.runner = runner
        self.commands = {
            "list": CommandSpec("List files directly inside a delegated workspace directory.",
                {"path": Field(str, required=False, max_length=256)},
                effects=("delegated_filesystem_read",)),
            "read": CommandSpec("Read a UTF-8 file in the delegated workspace.",
                {"path": Field(str, max_length=256)}, effects=("delegated_filesystem_read",)),
            "write": CommandSpec("Create or replace a UTF-8 file in the delegated workspace.",
                {"path": Field(str, max_length=256), "content": Field(str, max_length=8192)},
                mutating=True, effects=("delegated_filesystem_write",)),
        }
        if runner is not None:
            self.commands["run"] = CommandSpec(
                "Run an argument vector through the delegated environment's execution boundary.",
                {"command": Field(list, max_length=64),
                 "timeout_seconds": Field(int, minimum=1, maximum=60)}, mutating=True,
                effects=("delegated_process_execution", "runner_defined_effects"))
        binding = {"principal": context.principal, "scope": context.scope,
                   "workspace": str(self.root), "capability": self.name, "version": self.version}
        raw = json.dumps(binding, sort_keys=True, separators=(",", ":"))
        self.binding = raw
        self.database = self.journal / (hashlib.sha256(raw.encode()).hexdigest() + ".sqlite")

    def _initialize(self):
        if not self.database.exists():
            try:
                descriptor = os.open(self.database, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(descriptor)
            except FileExistsError:
                pass
        with closing(self._connect()) as db:
            db.execute("CREATE TABLE IF NOT EXISTS operations (operation_id TEXT PRIMARY KEY, "
                       "request TEXT NOT NULL, state TEXT NOT NULL, result TEXT)")

    def _connect(self):
        _private(self.journal)
        for path in (self.database, self.database.with_name(self.database.name + "-journal"),
                     self.database.with_name(self.database.name + "-wal"),
                     self.database.with_name(self.database.name + "-shm")):
            if not os.path.lexists(path):
                if path == self.database:
                    raise ValueError("Original operation journal is missing")
                continue
            info = path.lstat()
            if (path.resolve(strict=True) != path or path.is_symlink()
                    or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
                raise ValueError("Invalid operation journal")
            if os.name == "posix" and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077):
                raise ValueError("Operation journal permissions differ")
        db = sqlite3.connect(self.database.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=5)
        db.execute("PRAGMA trusted_schema=OFF")
        # DELETE journals need their unlink synced as well: FULL alone can
        # roll back the last acknowledged transaction after abrupt VM stop.
        db.execute("PRAGMA synchronous=EXTRA")
        return db

    def _path(self, value, *, directory=False):
        _directory(self.root)
        relative = Path(value)
        if (type(value) is not str or (not value and not directory) or relative.is_absolute()
                or relative.drive or any(part in ("..",) for part in relative.parts)
                or any(part.rstrip(" .") != part for part in relative.parts)
                or "\\" in value or ":" in value):
            raise ValueError("Path must stay inside the delegated workspace")
        candidate = self.root / relative
        if candidate == self.root and not directory:
            raise ValueError("A file path is required")
        if candidate.resolve(strict=False) != candidate:
            raise ValueError("Links are not delegated workspace paths")
        for item in (candidate, *candidate.parents):
            if item == self.root:
                break
            if item.is_symlink() or getattr(item, "is_junction", lambda: False)():
                raise ValueError("Links are not delegated workspace paths")
        if self.root != candidate and self.root not in candidate.parents:
            raise ValueError("Path leaves the delegated workspace")
        if candidate.exists() and not directory:
            info = candidate.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("Only ordinary, unlinked workspace files are delegated")
        reserved = {"CON", "PRN", "AUX", "NUL", *("COM" + str(i) for i in range(1, 10)),
                    *("LPT" + str(i) for i in range(1, 10))}
        if any(part.rstrip(" .").split(".")[0].upper() in reserved for part in relative.parts):
            raise ValueError("Device names are not workspace files")
        return candidate

    def _claim(self, operation_id, action, arguments):
        self._initialize()
        request = json.dumps({"binding": self.binding, "action": action, "arguments": arguments},
                             sort_keys=True, separators=(",", ":"), allow_nan=False)
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT request,state,result FROM operations WHERE operation_id=?",
                             (operation_id,)).fetchone()
            if row is not None:
                if row[0] != request:
                    return Outcome("rejected", reason="operation_conflict")
                return self._outcome(row[1], row[2])
            db.execute("INSERT INTO operations VALUES (?,?,'pending',NULL)", (operation_id, request))
            db.execute("COMMIT")
        return None

    @staticmethod
    def _outcome(state, result):
        if state != "completed" or result is None:
            return Outcome("unknown", reason="original_outcome_unconfirmed")
        return Outcome("known", json.loads(result))

    def _complete(self, operation_id, result):
        result = json_copy(result, 24576)
        with closing(self._connect()) as db:
            db.execute("UPDATE operations SET state='completed',result=? WHERE operation_id=? AND state='pending'",
                       (json.dumps(result, separators=(",", ":")), operation_id))
        return Outcome("known", result)

    def execute(self, action, arguments, operation_id):
        try:
            if action == "run":
                if (self.runner is None or not arguments["command"]
                        or any(type(part) is not str or not part or len(part) > 2048
                               or "\x00" in part for part in arguments["command"])):
                    return Outcome("rejected", reason="invalid_process_command")
                _directory(self.root)
            else:
                path = self._path(arguments.get("path", ""), directory=action == "list")
        except (ValueError, OSError):
            return Outcome("rejected", reason="invalid_workspace_path")
        if action == "list":
            try:
                entries, size, truncated = [], 0, False
                with os.scandir(path) as iterator:
                    for item in iterator:
                        size += len(json.dumps(item.name, ensure_ascii=False).encode("utf-8")) + 1
                        if len(entries) == 128 or size > 8192:
                            truncated = True
                            break
                        entries.append(item.name)
                return Outcome("known", {"entries": sorted(entries), "truncated": truncated})
            except OSError:
                return Outcome("known", {"error": "directory_unavailable"})
        if action == "read":
            try:
                with path.open("rb") as stream:
                    raw = stream.read(8193)
                if len(raw) > 8192:
                    return Outcome("known", {"error": "file_exceeds_read_limit"})
                return Outcome("known", {"path": arguments["path"], "content": raw.decode("utf-8")})
            except (OSError, UnicodeError):
                return Outcome("known", {"error": "file_unavailable_or_not_utf8"})
        existing = self._claim(operation_id, action, arguments)
        if existing is not None:
            return existing
        if action == "write":
            raw = arguments["content"].encode("utf-8")
            path.parent.mkdir(parents=True, exist_ok=True)
            path = self._path(arguments["path"])
            with path.open("wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            if os.name == "posix":
                descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
            return self._complete(operation_id, {"path": arguments["path"], "bytes_written": len(raw)})
        result = self.runner(list(arguments["command"]), cwd=self.root,
                             timeout_seconds=arguments["timeout_seconds"])
        if (type(result) is not dict or type(result.get("exit_code")) is not int
                or type(result.get("stdout")) is not str or type(result.get("stderr")) is not str):
            raise ValueError("Runner did not establish a terminal process result")
        stdout = result["stdout"].encode("utf-8")[:8192].decode("utf-8", errors="ignore")
        stderr = result["stderr"].encode("utf-8")[:8192].decode("utf-8", errors="ignore")
        return self._complete(operation_id, {"exit_code": result["exit_code"],
            "stdout": stdout, "stderr": stderr,
            "output_truncated": stdout != result["stdout"] or stderr != result["stderr"]})

    def lookup(self, operation_id):
        if not self.database.exists():
            return Outcome("unknown", reason="original_operation_missing")
        with closing(self._connect()) as db:
            row = db.execute("SELECT state,result FROM operations WHERE operation_id=?", (operation_id,)).fetchone()
        return (self._outcome(*row) if row is not None
                else Outcome("unknown", reason="original_operation_missing"))

    def operation_complete(self, operation_id, outcome):
        original = self.lookup(operation_id)
        return original.status == "known" and original.result == outcome["result"]
