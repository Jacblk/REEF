"""Delegated file tools and an optional trusted environment process runner.

The adapter confines its own file commands. A runner must separately enforce
its filesystem, process, network, installation and resource grants: a working
directory is not a process sandbox. No host shell is provided by default.
"""

import base64
import codecs
from contextlib import closing, contextmanager, ExitStack
import hashlib
import heapq
import json
import os
from pathlib import Path
import sqlite3
import stat
from uuid import uuid4

from reef.capabilities.contracts import CommandSpec, Field, Outcome, json_copy, validate_fields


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


@contextmanager
def _parent(root, parent, *, create=True):
    """Pin each POSIX component and sync any new directory entry."""
    if os.name != "posix":
        if create:
            parent.mkdir(parents=True, exist_ok=True)
        _directory(parent)
        yield None
        return
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        fd = os.open(root, flags)
        stack.callback(os.close, fd)
        for component in parent.relative_to(root).parts:
            try:
                child = os.open(component, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(component, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                os.fsync(fd)
                child = os.open(component, flags, dir_fd=fd)
            stack.callback(os.close, child)
            fd = child
        yield fd


def _version(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink, info.st_size, info.st_mtime_ns,
            info.st_ctime_ns, info.st_uid, info.st_gid)


@contextmanager
def _regular_file(path, parent, flags, expected):
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path.name if parent is not None else path, flags, dir_fd=parent)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or _version(info) != _version(expected):
            raise ValueError("Workspace target changed")
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _reader(root, path):
    with _parent(root, path.parent, create=False) as parent:
        expected = path.lstat()
        if not stat.S_ISREG(expected.st_mode) or expected.st_nlink != 1:
            raise ValueError("Workspace file unavailable")
        with _regular_file(path, parent, os.O_RDONLY, expected) as fd:
            with os.fdopen(fd, "rb", closefd=False) as stream:
                yield stream


class _MetadataRefused(ValueError):
    """No replacement has been published."""


def _check_replacement(path, parent, original):
    # Rename alone checks directory access, not file write access.
    with _regular_file(path, parent, os.O_WRONLY, original) as fd:
        if hasattr(os, "listxattr"):
            try:
                attributes = os.listxattr(fd)
            except OSError:
                raise _MetadataRefused("workspace_metadata_unavailable") from None
            if attributes:
                # The adapter cannot discard or transfer ACLs, labels or capabilities.
                raise _MetadataRefused("workspace_metadata_unsupported")


def _publish(root, path, raw):
    """Publish once, under the original journal's write transaction.

    The trusted embedding owns both directories. Check for outside edits
    during staging. Arbitrary non-cooperating processes have no CAS contract.
    """
    with _parent(root, path.parent) as parent:
        def relative(name):
            return name if parent is not None else path.parent / name

        def current(name):
            try:
                info = os.stat(relative(name), dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                return None
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("Invalid workspace replacement")
            return info

        original = current(path.name)
        if original is not None:
            _check_replacement(path, parent, original)
        temporary = ".reef-write-" + uuid4().hex
        fd = os.open(relative(temporary), os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parent)
        created = os.fstat(fd)
        published = False
        try:
            with os.fdopen(fd, "w+b") as stream:
                if stream.write(raw) != len(raw):
                    raise OSError("Short workspace write")
                stream.flush()
                if original is not None and parent is not None:
                    if (created.st_uid, created.st_gid) != (original.st_uid, original.st_gid):
                        os.fchown(fd, original.st_uid, original.st_gid)
                    # Never transfer privilege bits to new file content.
                    os.fchmod(fd, original.st_mode & 0o777)
                staged = os.fstat(fd)
                os.fsync(fd)
                stream.seek(0)
                if stream.read(len(raw) + 1) != raw:
                    raise ValueError("Workspace staged content changed")
            _directory(path.parent)
            if parent is not None and not os.path.samestat(os.fstat(parent), path.parent.stat()):
                raise ValueError("Workspace parent changed")
            checked = current(path.name)
            candidate = current(temporary)
            if (candidate is None or _version(staged) != _version(candidate)
                    or candidate.st_size != len(raw)
                    or (checked is None) != (original is None)
                    or original is not None and _version(checked) != _version(original)):
                raise ValueError("Workspace file changed during staging")
            os.replace(relative(temporary), relative(path.name), src_dir_fd=parent, dst_dir_fd=parent)
            published = True
            if parent is not None:
                os.fsync(parent)
        finally:
            if not published:
                try:
                    left = os.stat(relative(temporary), dir_fd=parent, follow_symlinks=False)
                    if os.path.samestat(created, left):
                        os.unlink(relative(temporary), dir_fd=parent)
                except FileNotFoundError:
                    pass


def _fit_text(text, limit):
    """Longest prefix fitting a UTF-8 JSON string, including quotes."""
    def fits(end):
        return len(json.dumps(text[:end], ensure_ascii=False).encode("utf-8")) <= limit

    if fits(len(text)):
        return text
    low, high = 0, len(text)
    while low + 1 < high:
        middle = (low + high) // 2
        if fits(middle):
            low = middle
        else:
            high = middle
    return text[:low]


def _page(stream, arguments, *, legacy=False):
    """Read a page of a live file. Offsets always refer to source bytes."""
    start = arguments.get("offset_bytes", 0)
    encoding = arguments.get("encoding", "utf-8")
    size = min(arguments.get("max_bytes", 22528), 16383 if encoding == "base64" else 22528)
    end = os.fstat(stream.fileno()).st_size
    if legacy and end > 8192:
        return {"error": "file_exceeds_read_limit"}
    position = min(start, end) if start >= 0 else max(0, end + start)
    stream.seek(position)
    raw = stream.read(min(size, end - position))
    if encoding == "base64":
        content = base64.b64encode(raw).decode("ascii")
        count = len(raw)
    else:
        # A negative offset can land in the middle of a UTF-8 character.
        if start < 0:
            while raw and 128 <= raw[0] < 192 and position > 0:
                raw = raw[1:]
                position += 1
        elif start > 0 and raw and 128 <= raw[0] < 192:
            return {"error": "offset_not_utf8_boundary"}
        text, _ = codecs.utf_8_decode(raw, "strict", position + len(raw) >= end)
        # Reserve space for the path, offsets and envelope, including escaping.
        content = _fit_text(text, 22528)
        count = len(content.encode("utf-8"))
        if legacy and "offset_bytes" not in arguments and count == end:
            return {"path": arguments["path"], "content": content}
    return {"path": arguments["path"], "content": content, "encoding": encoding,
            "offset_bytes": position, "next_offset_bytes": position + count,
            "file_bytes": end, "eof": position + count >= end}


def _validate_receipt(result):
    fields = {"exit_code": Field(int), "timed_out": Field(bool), "output_truncated": Field(bool),
              "stdout": Field(str), "stderr": Field(str), "stdout_bytes": Field(int, minimum=0),
              "stderr_bytes": Field(int, minimum=0)}
    if type(result) is dict and result.get("output_truncated") is True:
        fields.update(stdout_path=Field(str), stderr_path=Field(str))
    validate_fields(fields, result)
    for name in ("stdout", "stderr"):
        if result["output_truncated"]:
            if not result[name + "_path"]:
                raise ValueError("No guest output location")
        elif len(result[name].encode("utf-8")) != result[name + "_bytes"]:
            raise ValueError("Incomplete process output")


class WorkspaceAdapter:
    """Bound file access; optional execution delegates only to a trusted runner.

    ``runner(command, *, cwd, timeout_seconds)`` must return ``exit_code``,
    ``stdout`` and ``stderr``. It owns process isolation and resource enforcement.
    The optional member_runner receives the operation_id as well and returns
    a context manager yielding a bounded terminal receipt. The journal is
    committed inside that context so log cleanup can depend on success.
    This boundary owns guest deadlines and full logs and enables file paging.
    The journal must be outside the writable workspace. The trusted embedding
    account protects both roots; this is not isolation from other local users.
    """

    name, version = "workspace", 1
    lookup_effects = ("original_workspace_operation_observation",)
    list_description = ("List up to 128 names in order. Pass next_cursor as cursor with the same path "
                        "until truncated is false. Restart on directory_changed.")
    write_description = ("Create or replace a UTF-8 file. At most 8192 content characters, "
                         "16000 UTF-8 bytes for compact JSON tool arguments and 16384 for the entire "
                         "command including path, escaping and operation ID.")

    @staticmethod
    def list_fields():
        return {"path": Field(str, required=False, max_length=256),
                "cursor": Field(str, required=False, max_length=2048)}

    @staticmethod
    def write_fields():
        return {"path": Field(str, max_length=256), "content": Field(str, max_length=8192)}

    @staticmethod
    def legacy_run_fields():
        return {"command": Field(list, max_length=64), "timeout_seconds": Field(int, minimum=1, maximum=60)}

    @staticmethod
    def member_run_fields():
        return {"command": Field(list), "timeout_seconds": Field(int, required=False, minimum=1)}

    @staticmethod
    def member_read_fields():
        return {"path": Field(str, max_length=256), "offset_bytes": Field(int, required=False),
                "max_bytes": Field(int, minimum=4, required=False),
                "encoding": Field(str, choices=("utf-8", "base64"), required=False)}

    def __init__(self, context, root, *, journal_root, runner=None, member_runner=None):
        self.context = context
        self.root, self.journal = _directory(root), _directory(journal_root)
        _private(self.journal)
        if self.journal == self.root or self.root in self.journal.parents:
            raise ValueError("Operation journal cannot be inside the writable workspace")
        if runner is not None and not callable(runner):
            raise ValueError("Runner must be a trusted delegated execution boundary")
        if member_runner is not None and (runner is not None or not callable(member_runner)):
            raise ValueError("Choose one delegated execution boundary")
        self.member_runner = member_runner
        self.runner = member_runner if member_runner is not None else runner
        self.commands = {
            "list": CommandSpec(self.list_description, self.list_fields(),
                effects=("delegated_filesystem_read",)),
            "read": CommandSpec("Read up to 8192 UTF-8 bytes. If eof is false, continue at next_offset_bytes.",
                {"path": Field(str, max_length=256), "offset_bytes": Field(int, required=False, minimum=0)},
                effects=("delegated_filesystem_read",)),
            "write": CommandSpec(self.write_description, self.write_fields(),
                mutating=True, effects=("delegated_filesystem_write",)),
        }
        if member_runner is not None:
            self.commands["read"] = CommandSpec("Read a page from a member workspace file.",
                self.member_read_fields(), effects=("delegated_filesystem_read",))
        if self.runner is not None:
            self.commands["run"] = CommandSpec(
                "Run an argument vector through the delegated environment's execution boundary.",
                self.member_run_fields() if member_runner is not None else self.legacy_run_fields(),
                mutating=True,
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
            try:
                info = path.lstat()
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                        or path.resolve(strict=True) != path or path.is_symlink()):
                    raise ValueError("Invalid operation journal")
            except FileNotFoundError:
                # Another command may have committed and unlinked a temporary
                # SQLite file. The original database itself remains mandatory.
                if path == self.database:
                    raise ValueError("Original operation journal is missing") from None
                continue
            if os.name == "posix" and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077):
                raise ValueError("Operation journal permissions differ")
        db = sqlite3.connect(self.database.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=5)
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            # DELETE journals need their unlink synced as well: FULL alone can
            # roll back the last acknowledged transaction after abrupt VM stop.
            db.execute("PRAGMA synchronous=EXTRA")
            return db
        except BaseException:
            db.close()
            raise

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
            if action == "write":
                path = self._path(arguments["path"])
                try:
                    original = path.lstat()
                    with _parent(self.root, path.parent, create=False) as parent:
                        _check_replacement(path, parent, original)
                except FileNotFoundError:
                    pass  # New files are checked again at publication.
                except _MetadataRefused as error:
                    db.execute("INSERT INTO operations VALUES (?,?,'rejected',?)",
                               (operation_id, request, str(error)))
                    db.commit()
                    return Outcome("rejected", reason=str(error))
            db.execute("INSERT INTO operations VALUES (?,?,'pending',NULL)", (operation_id, request))
            db.execute("COMMIT")
        return None

    @staticmethod
    def _outcome(state, result):
        if state == "rejected" and result in ("workspace_metadata_unsupported", "workspace_metadata_unavailable"):
            return Outcome("rejected", reason=result)
        if state != "completed" or result is None:
            return Outcome("unknown", reason="original_outcome_unconfirmed")
        return Outcome("known", json.loads(result))

    def _complete(self, operation_id, result, *, publish=None):
        result = json_copy(result, 24576)
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            saved = db.execute("UPDATE operations SET state='completed',result=? "
                               "WHERE operation_id=? AND state='pending'",
                               (json.dumps(result, separators=(",", ":")), operation_id))
            if saved.rowcount != 1:
                raise ValueError("Original operation is no longer pending")
            if publish is not None:
                try:
                    publish()
                except _MetadataRefused as error:
                    db.execute("UPDATE operations SET state='rejected',result=? WHERE operation_id=?",
                               (str(error), operation_id))
                    db.commit()
                    return Outcome("rejected", reason=str(error))
            db.commit()
        return Outcome("known", result)

    def _list(self, path, cursor):
        def stamp():
            value = (self.binding, str(path), _version(path.stat()))
            return hashlib.sha256(json.dumps(value).encode()).hexdigest()

        before = stamp()
        after = ""
        if cursor:
            version, sep, encoded = cursor.partition(".")
            if not sep or version != before:
                return {"error": "directory_changed"}
            try:
                after = base64.b64decode(encoded, validate=True).decode("utf-8")
            except (ValueError, UnicodeError):
                return {"error": "invalid_directory_cursor"}
        # Keyset pagination needs only one page plus a lookahead in memory.
        with os.scandir(path) as iterator:
            names = heapq.nsmallest(129, (item.name for item in iterator if item.name > after))
        if stamp() != before:
            return {"error": "directory_changed"}
        entries, size = [], 0
        for name in names:
            size += len(json.dumps(name, ensure_ascii=False).encode("utf-8")) + 1
            if len(entries) == 128 or size > 8192:
                if not entries:
                    return {"error": "directory_entry_too_large"}
                token = before + "." + base64.b64encode(entries[-1].encode()).decode("ascii")
                return {"entries": entries, "truncated": True, "next_cursor": token}
            entries.append(name)
        return {"entries": entries, "truncated": False}

    def execute(self, action, arguments, operation_id):
        try:
            if action == "run":
                if (self.runner is None or not arguments["command"]
                        or any(type(part) is not str or not part or "\x00" in part
                               or (self.member_runner is None and len(part) > 2048)
                               for part in arguments["command"])):
                    return Outcome("rejected", reason="invalid_process_command")
                _directory(self.root)
            else:
                path = self._path(arguments.get("path", ""), directory=action == "list")
        except (ValueError, OSError):
            return Outcome("rejected", reason="invalid_workspace_path")
        if action == "list":
            try:
                return Outcome("known", self._list(path, arguments.get("cursor")))
            except (OSError, UnicodeError):
                return Outcome("known", {"error": "directory_unavailable"})
        if action == "read":
            try:
                with _reader(self.root, path) as stream:
                    return Outcome("known", _page(stream, arguments, legacy=self.member_runner is None))
            except (OSError, ValueError):
                return Outcome("known", {"error": "file_unavailable_or_not_utf8"})
        existing = self._claim(operation_id, action, arguments)
        if existing is not None:
            return existing
        if action == "write":
            raw = arguments["content"].encode("utf-8")
            return self._complete(operation_id, {"path": arguments["path"], "bytes_written": len(raw)},
                                  publish=lambda: _publish(self.root, self._path(arguments["path"]), raw))
        if self.member_runner is not None:
            with self.member_runner(list(arguments["command"]), cwd=self.root,
                    timeout_seconds=arguments.get("timeout_seconds"), operation_id=operation_id) as result:
                _validate_receipt(result)
                return self._complete(operation_id, result)
            raise ValueError("Member runner suppressed an unavailable outcome")
        result = self.runner(list(arguments["command"]), cwd=self.root,
                             timeout_seconds=arguments["timeout_seconds"])
        if (type(result) is not dict or type(result.get("exit_code")) is not int
                or type(result.get("stdout")) is not str or type(result.get("stderr")) is not str):
            raise ValueError("Runner did not establish a terminal process result")
        # Both prefixes must also fit the *escaped* terminal receipt.
        def prefix(value):
            return _fit_text(value[:8192].encode("utf-8")[:8192].decode("utf-8", errors="ignore"), 12000)

        stdout, stderr = prefix(result["stdout"]), prefix(result["stderr"])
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
