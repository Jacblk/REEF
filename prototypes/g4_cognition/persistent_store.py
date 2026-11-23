"""Open B's released continuation through its persistent principal directory."""

from contextlib import closing
import errno
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile


spec = importlib.util.spec_from_file_location("resume_store", Path(__file__).with_name("resume_store.py"))
resume = importlib.util.module_from_spec(spec)
spec.loader.exec_module(resume)
check = resume.require_state


def root_directory(path):
    info = path.lstat()
    check(path.resolve(strict=True) == path and stat.S_ISDIR(info.st_mode)
          and info.st_uid == 0 and not (info.st_mode & 0o022))


def read_head(role, uid, gid):
    root_directory(role.parent)
    root_directory(role)
    path = role / "head.json"
    info = path.lstat()
    check(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o440
          and (info.st_uid, info.st_gid) == (0, gid) and info.st_nlink == 1 and info.st_size <= 512)
    head = json.loads(path.read_bytes())
    check(set(head) == {"format", "principal", "uid", "generation", "sha256"}
          and head["format"] == "reef-private-head-v1" and head["principal"] == "B"
          and type(head["uid"]) is int and head["uid"] == uid > 0
          and type(head["generation"]) is int and head["generation"] > 0
          and resume.hash_id(head["sha256"]))
    return head


def checkpoint_bytes(path, expected):
    check(path.resolve(strict=True) == path and stat.S_ISREG(path.lstat().st_mode))
    check(not any(os.path.lexists(path.with_name(path.name + suffix)) for suffix in ("-wal", "-shm", "-journal")))
    with path.open("rb") as stream:
        data = stream.read((1 << 20) + 1)
    check(0 < len(data) <= 1 << 20 and hashlib.sha256(data).hexdigest() == expected)
    return data


def decode(data):
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(data)
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        [(op, checkpoint, task_json, result_json)] = db.execute(
            "SELECT operation,checkpoint_sha256,task_json,result_json FROM completion").fetchall()
        task, result = json.loads(task_json), json.loads(result_json)
        check(set(task) == set(resume.TASK_FIELDS) and task["status"] == "complete"
              and task["operation"] == op and resume.hash_id(op, 32)
              and all(resume.hash_id(digest) for digest in (checkpoint, task["revision_sha256"], task["source_sha256"]))
              and isinstance(result, dict) and bool(result))
        source = {"status": "ready", "task": task, "result": result, "result_count": 1,
                  "checkpoint_sha256": checkpoint}
        state = resume.read_state(db, source)
        check(state["disposition"] is not None)
        return state


def handle(role, request):
    if os.path.lexists(role / "return") or request.get("op") in (
            "submit-rule", "submit-defer", "submit-revision", "read-rule", "inbox", "publish-contact"):
        entry = importlib.util.spec_from_file_location("return_state", Path(__file__).with_name("return_store.py"))
        state = importlib.util.module_from_spec(entry)
        entry.loader.exec_module(state)
        return state.handle(role, request)
    for folder, module in (("followup", "followup_store"), ("index-offer", "index_store")):
        if os.path.lexists(role / folder):
            entry = importlib.util.spec_from_file_location(module, Path(__file__).with_name(module + ".py"))
            activity = importlib.util.module_from_spec(entry)
            entry.loader.exec_module(activity)
            return activity.handle(role, request)
    action = request["op"]
    if action not in ("open", "query", "inspect", "decide"):
        raise ValueError("Unexpected persistent-state request")
    try:
        uid, gid = os.geteuid(), os.getegid()
        head = read_head(role, uid, gid)
        folder = role / "private"
        path = folder / "checkpoint.sqlite"
        resume.prior.owned(folder, True)
        resume.prior.owned(path, False)
        state = decode(checkpoint_bytes(path, head["sha256"]))
        check(read_head(role, uid, gid) == head)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        return resume.UNKNOWN.copy()
    if action in ("query", "decide") and request.get("operation") != state["task"]["operation"]:
        raise ValueError("Unknown original operation")
    if action == "decide":
        if (request.get("revision_sha256") != state["task"]["revision_sha256"]
                or {k: request[k] for k in ("choice", "followup")} != state["disposition"]):
            raise ValueError("Conflicting disposition for the released completion")
    return state


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def install(role_dir, source, expected_sha256, uid, gid):
    """Admit one verified release. A retry can only reuse that exact healthy installation."""
    check(os.geteuid() == 0 and uid > 0 and gid > 0 and resume.hash_id(expected_sha256))
    root_directory(role_dir.parent)
    data = checkpoint_bytes(source, expected_sha256)
    decode(data)
    head = {"format": "reef-private-head-v1", "principal": "B", "uid": uid,
            "generation": 1, "sha256": expected_sha256}
    created = False
    if not os.path.lexists(role_dir):
        with tempfile.TemporaryDirectory(prefix=".import-", dir=role_dir.parent) as staging:
            staged = Path(staging) / "role"
            staged.mkdir(mode=0o700)
            private = staged / "private"
            private.mkdir(mode=0o700)
            checkpoint = private / "checkpoint.sqlite"
            for path, payload, owner, group, mode in (
                    (checkpoint, data, uid, gid, 0o600),
                    (staged / "head.json", (resume.encoded(head) + "\n").encode(), 0, gid, 0o440)):
                with path.open("xb") as stream:
                    stream.write(payload)
                    stream.flush()
                    os.fchown(stream.fileno(), owner, group)
                    os.fchmod(stream.fileno(), mode)
                    os.fsync(stream.fileno())
            os.chown(private, uid, gid)
            private.chmod(0o700)
            sync_directory(private)
            staged.chmod(0o711)
            sync_directory(staged)
            try:
                staged.rename(role_dir)
                created = True
            except OSError as error:
                if error.errno not in (errno.EEXIST, errno.ENOTEMPTY):
                    raise
            sync_directory(role_dir.parent)
    check(read_head(role_dir, uid, gid) == head)
    private = role_dir / "private"
    path = private / "checkpoint.sqlite"
    for item, mode in ((private, stat.S_IFDIR | 0o700), (path, stat.S_IFREG | 0o600)):
        info = item.lstat()
        check(item.resolve(strict=True) == item and (info.st_uid, info.st_gid, info.st_mode) == (uid, gid, mode))
    check(path.lstat().st_nlink == 1 and checkpoint_bytes(path, expected_sha256) == data)
    return {"created": created, "head": head, "role_directory": str(role_dir)}


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3) or sys.argv[1] != "private":
        raise ValueError("Expected the authenticated private principal directory")
    data = sys.stdin.buffer.read(4097)
    if not 0 < len(data) <= 4096:
        raise ValueError("Invalid private request size")
    role = Path(sys.argv[2]) if len(sys.argv) == 3 else Path(__file__).resolve().parent.parent / "B"
    print(resume.encoded(handle(role, json.loads(data))))
