"""Publish B's bounded page index against the existing private generation."""

from contextlib import contextmanager
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile


spec = importlib.util.spec_from_file_location("private_history", Path(__file__).with_name("persistent_store.py"))
legacy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(legacy)
check = legacy.check
OFFER_FORMAT = "reef-private-index-offer-v1"
EDITION_FORMAT = "reef-private-index-edition-v1"


def canonical(value):
    return (legacy.resume.encoded(value) + "\n").encode("ascii")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def receipt_for(bound, request):
    """Bind a guest-authored result to the original operation, input and parent head."""
    keys = {"op", "operation", "expected_generation", "expected_head_sha256", "source_sha256", "choice", "entries"}
    if (set(request) != keys or request["op"] != "submit-index" or request["operation"] != bound["operation"]
            or type(request["expected_generation"]) is not int or request["expected_generation"] != 1
            or request["expected_head_sha256"] != bound["base_head_sha256"]
            or request["source_sha256"] != bound["source_sha256"]):
        raise ValueError("Submission differs from the admitted operation, source or parent generation")
    rows = request["entries"]
    choice = request["choice"]
    if choice not in ("index", "defer") or not isinstance(rows, list) or len(rows) != (3 if choice == "index" else 0):
        raise ValueError("Unexpected page count or private choice")
    for page, item in enumerate(rows, 1):
        if (not isinstance(item, dict) or set(item) != {"page", "title"} or type(item["page"]) is not int
                or item["page"] != page or not isinstance(item["title"], str)
                or not re.fullmatch(r"[A-Za-z][A-Za-z0-9 -]{0,62}", item["title"])):
            raise ValueError("Invalid submitted page-index entry")
    return {"operation": bound["operation"], "source_sha256": bound["source_sha256"],
            "generation": 2, "choice": choice, "entries": rows}


def edition_path(role, digest):
    check(legacy.resume.hash_id(digest))
    return role / "editions" / (digest + ".json")


def sealed_directory(path, gid):
    legacy.root_directory(path)
    info = path.stat()
    check(info.st_gid == gid and stat.S_IMODE(info.st_mode) == 0o750)


def sealed_bytes(path, gid):
    # Every ancestor of a sealed file is controlled by the trusted publisher.
    info = path.lstat()
    check((info.st_uid, info.st_gid, info.st_mode) == (0, gid, stat.S_IFREG | 0o440)
          and info.st_nlink == 1 and 0 < info.st_size <= 4096)
    return path.read_bytes()


def history_bytes(role, uid, gid, digest):
    # B owns the legacy working directory. Open its one regular file relative to a
    # checked directory descriptor, including when the publisher is running as root.
    directory = os.open(role / "private", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(directory)
        check((info.st_uid, info.st_gid, info.st_mode) == (uid, gid, stat.S_IFDIR | 0o700))
        check(not ({"checkpoint.sqlite-wal", "checkpoint.sqlite-shm", "checkpoint.sqlite-journal"}
                   & set(os.listdir(directory))))
        fd = os.open("checkpoint.sqlite", os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            check((info.st_uid, info.st_gid, info.st_mode) == (uid, gid, stat.S_IFREG | 0o600)
                  and info.st_nlink == 1 and 0 < info.st_size <= 1 << 20)
            data = stream.read((1 << 20) + 1)
            check(len(data) == info.st_size and sha(data) == digest)
            return data
    finally:
        os.close(directory)


def validate_source(source):
    if not (isinstance(source, bytes) and 0 < len(source) <= 1024 and source.endswith(b"\n")
            and all(c == 10 or 32 <= c < 127 for c in source)):
        raise ValueError("Invalid bounded private source")
    return source.decode("ascii")


def read_offer(role, uid, gid):
    folder = role / "index-offer"
    sealed_directory(folder, gid)
    raw = sealed_bytes(folder / "offer.json", gid)
    bound = json.loads(raw)
    check(set(bound) == {"format", "operation", "source_sha256", "base_generation", "base_head_sha256"}
          and raw == canonical(bound) and bound["format"] == OFFER_FORMAT and type(bound["base_generation"]) is int
          and bound["base_generation"] == 1 and legacy.resume.hash_id(bound["operation"], 32)
          and all(legacy.resume.hash_id(bound[key]) for key in ("source_sha256", "base_head_sha256")))
    previous_raw = sealed_bytes(folder / "base-head.json", gid)
    check(previous_raw == canonical({
        "format": "reef-private-head-v1", "principal": "B", "uid": uid, "generation": 1,
        "sha256": bound["base_head_sha256"]}))
    source = sealed_bytes(folder / "source.txt", gid)
    check(sha(source) == bound["source_sha256"])
    return bound, validate_source(source)


def edition(bound, receipt):
    return {"format": EDITION_FORMAT, "previous_generation": 1,
            "previous_head_sha256": bound["base_head_sha256"], "receipt": receipt}


def from_edition(role, gid, bound, digest):
    raw = sealed_bytes(edition_path(role, digest), gid)
    check(sha(raw) == digest)
    saved = json.loads(raw)
    receipt = saved["receipt"]
    checked = receipt_for(bound, {"op": "submit-index", "operation": receipt["operation"],
                          "source_sha256": receipt["source_sha256"], "expected_generation": 1,
                          "expected_head_sha256": bound["base_head_sha256"],
                          "choice": receipt["choice"], "entries": receipt["entries"]})
    check(raw == canonical(edition(bound, checked)))
    return checked


def read_state(role, uid, gid, *, retry_edition=None):
    head = legacy.read_head(role, uid, gid)
    bound, source = read_offer(role, uid, gid)
    sealed_directory(role / "editions", gid)
    names = {p.name for p in (role / "editions").iterdir()}
    history = legacy.decode(history_bytes(role, uid, gid, bound["base_head_sha256"]))
    check(history["task"]["operation"] != bound["operation"])
    if head["generation"] == 1:
        check(head["sha256"] == bound["base_head_sha256"])
        # A retry can finish an exact prepared edition after a publisher interruption.
        # A reader that sees it before the head advances holds the operation.
        check(not names or (retry_edition and names == {retry_edition + ".json"}
                            and from_edition(role, gid, bound, retry_edition)))
        receipt = None
        status = "pending"
    else:
        check(head["generation"] == 2 and names == {head["sha256"] + ".json"})
        receipt = from_edition(role, gid, bound, head["sha256"])
        status = "complete" if receipt["choice"] == "index" else "deferred"
    check(head == legacy.read_head(role, uid, gid))
    return bound, {"status": "ready", "generation": head["generation"], "head_sha256": head["sha256"],
                   "history": history, "activity": {"operation": bound["operation"], "kind": "page-index",
                   "status": status, "source_sha256": bound["source_sha256"], "source_text": source, "receipt": receipt}}


def handle(role, request):
    uid, gid = os.geteuid(), os.getegid()
    check(uid > 0 and gid > 0 and not os.getgroups())
    action = request["op"]
    # An exact retry can finish a prepared edition after a publisher interruption.
    retry = None
    if action == "submit-index":
        try:
            legacy.root_directory(role.parent)
            legacy.root_directory(role)
            bound, _ = read_offer(role, uid, gid)
        except (OSError, ValueError, KeyError, TypeError):
            return legacy.resume.UNKNOWN.copy()
        receipt = receipt_for(bound, request)
        retry = sha(canonical(edition(bound, receipt)))
    try:
        bound, view = read_state(role, uid, gid, retry_edition=retry)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        return legacy.resume.UNKNOWN.copy()
    if action in ("open", "inspect") and set(request) == {"op"}:
        return view
    if action == "query" and set(request) == {"op", "operation"}:
        if request["operation"] == bound["operation"]:
            return view
        if request["operation"] == view["history"]["task"]["operation"]:
            return view["history"]
    if action == "decide":
        history = view["history"]
        decision = {"op": "decide", "operation": history["task"]["operation"],
                    "revision_sha256": history["task"]["revision_sha256"], **history["disposition"]}
        if request == decision:
            return history
    if action == "submit-index":
        if view["activity"]["receipt"] not in (None, receipt):
            raise ValueError("Conflicting replay of the original private decision")
        return {"status": "authorized", "request": request}
    raise ValueError("Unbound private operation or query")


@contextmanager
def publisher_lock(role):
    import fcntl
    check(os.geteuid() == 0)
    legacy.root_directory(role.parent)
    legacy.root_directory(role)
    descriptor = os.open(role, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def sealed_file(path, payload, gid):
    with path.open("xb") as stream:
        stream.write(payload)
        stream.flush()
        os.fchown(stream.fileno(), 0, gid)
        os.fchmod(stream.fileno(), 0o440)
        os.fsync(stream.fileno())


def group_directory(path, gid):
    path.mkdir(mode=0o700)
    os.chown(path, 0, gid)
    path.chmod(0o750)


def offer(role, uid, gid, operation, source, expected_source_sha256):
    """Admit one sealed input without modifying the existing head or history."""
    validate_source(source)
    check(legacy.resume.hash_id(operation, 32) and uid > 0 and gid > 0 and sha(source) == expected_source_sha256)
    with publisher_lock(role):
        head = legacy.read_head(role, uid, gid)
        folder = role / "index-offer"
        if not os.path.lexists(folder):
            check(head["generation"] == 1)
            history = legacy.decode(history_bytes(role, uid, gid, head["sha256"]))
            check(history["task"]["operation"] != operation)
            bound = {"format": OFFER_FORMAT, "base_generation": 1, "operation": operation,
                     "source_sha256": expected_source_sha256, "base_head_sha256": head["sha256"]}
            editions = role / "editions"
            if not os.path.lexists(editions):
                group_directory(editions, gid)
            sealed_directory(editions, gid)
            check(not list(editions.iterdir()))
            with tempfile.TemporaryDirectory(prefix=".admit-index-", dir=role) as temp:
                staged = Path(temp) / "offer"
                group_directory(staged, gid)
                sealed_file(staged / "source.txt", source, gid)
                sealed_file(staged / "offer.json", canonical(bound), gid)
                sealed_file(staged / "base-head.json", sealed_bytes(role / "head.json", gid), gid)
                legacy.sync_directory(staged)
                staged.rename(folder)
                legacy.sync_directory(role)
        bound, _ = read_state(role, uid, gid)
        check(bound["operation"] == operation and bound["source_sha256"] == expected_source_sha256)
        return bound


def publish(role, uid, gid, request):
    """Compare and publish the authorized B request under a root-owned, per-role lock."""
    with publisher_lock(role):
        bound, _ = read_offer(role, uid, gid)
        receipt = receipt_for(bound, request)
        raw = canonical(edition(bound, receipt))
        digest = sha(raw)
        _, view = read_state(role, uid, gid, retry_edition=digest)
        previous = view["activity"]["receipt"]
        if previous is not None:
            if previous != receipt:
                raise ValueError("Conflicting replay of the original private decision")
            return previous
        path = edition_path(role, digest)
        head = legacy.read_head(role, uid, gid)
        check(head["generation"] == 1 and head["sha256"] == bound["base_head_sha256"])
        with tempfile.TemporaryDirectory(prefix=".publish-index-", dir=role) as temp:
            staged = Path(temp)
            if not os.path.lexists(path):
                sealed_file(staged / "edition", raw, gid)
                (staged / "edition").rename(path)
            check(sealed_bytes(path, gid) == raw)
            legacy.sync_directory(path.parent)
            sealed_file(staged / "head", canonical({**head, "generation": 2, "sha256": digest}), gid)
            os.replace(staged / "head", role / "head.json")
            legacy.sync_directory(role)
        return receipt
