"""Bounded projection of conversation metadata at one recovery checkpoint."""

import hashlib
import re
import shutil

from reef._foundation import canonical


MAX_PART_BYTES = 1024**2
FORMAT = "reef-critical-recovery-v2"
SECTIONS = frozenset(("private", "groups", "memberships", "invitations", "operations", "wakes",
                      "peer_chats", "offers", "offer_receipts", "closed_contacts", "published_contacts"))


def name(index, *, sealed=False):
    return f"chat-{index:08d}." + ("sealed" if sealed else "json")


def check_members(root, fixed, count, *, sealed=False, staged=False):
    """Require each contiguous ordinal once. Never open a manifest-supplied path."""
    found = 0
    required = set(fixed)
    for path in root.iterdir():
        # The inert view may have unrelated operator files. Never use any of
        # them as authority, recovery data or an extension of the part set.
        if staged and path.name not in required and not path.name.startswith("chat-"):
            continue
        if path.is_symlink() or not path.is_file():
            raise ValueError("Unexpected recovery bundle member")
        if path.name in required:
            required.remove(path.name)
            continue
        match = re.fullmatch(r"chat-([0-9]{8,})\.(json|sealed)", path.name)
        if not match or int(match[1]) >= count or name(int(match[1]), sealed=sealed) != path.name:
            raise ValueError("Unexpected recovery bundle member")
        found += 1
    if required or found != count:
        raise ValueError("Incomplete recovery bundle")


class Inventory:
    """A fixed-size manifest binds ordered lengths and every part's digest."""

    def __init__(self):
        self.hash = hashlib.sha256()
        self.count = self.size = 0

    def add(self, value):
        self.hash.update(len(value).to_bytes(8, "big"))
        self.hash.update(hashlib.sha256(value).digest())
        self.count += 1
        self.size += len(value)

    def summary(self):
        return {"count": self.count, "bytes": self.size, "sha256": self.hash.hexdigest()}


def validate(summary, *, overhead=0):
    if (type(summary) is not dict or set(summary) != {"count", "bytes", "sha256"}
            or type(summary["count"]) is not int or type(summary["bytes"]) is not int
            or not 0 < summary["count"] <= summary["bytes"] <= summary["count"] * (MAX_PART_BYTES + overhead)
            or type(summary["sha256"]) is not str or not re.fullmatch("[0-9a-f]{64}", summary["sha256"])):
        raise ValueError("Invalid recovery part inventory")


class Capture:
    """Spool projected records only. Keep one part in memory, without listing all parts."""

    def __init__(self, stream, parent, operation, limit, reserve):
        self.stream, self.parent = stream, parent
        self.operation, self.limit, self.reserve = operation, limit, reserve
        self.inventory = Inventory()
        self._buffer = bytearray()

    def rows(self, section, rows):
        if section not in SECTIONS:
            raise ValueError("Unexpected conversation recovery section")
        count = 0
        for record in rows:
            line = canonical([section, record]).encode("ascii")
            if len(self._buffer) + len(line) + 3 > self.limit:
                self.flush()
            if not self._buffer:
                header = canonical({"operation_id": self.operation, "index": self.inventory.count})
                self._buffer.extend(header[:-1].encode("ascii") + b',"records":[')
                if len(self._buffer) + len(line) + 3 > self.limit:
                    raise ValueError("Conversation recovery row exceeds part size")
            else:
                self._buffer.extend(b",")
            self._buffer.extend(line)
            count += 1
        return count

    def flush(self):
        if not self._buffer:
            return
        self._buffer.extend(b"]}")
        if shutil.disk_usage(self.parent).free < len(self._buffer) + self.reserve + 8:
            raise ValueError("Insufficient chat capture space")
        self.inventory.add(self._buffer)
        self.stream.write(len(self._buffer).to_bytes(8, "big"))
        self.stream.write(self._buffer)
        self._buffer.clear()

    def publish(self, folder, write):
        self.stream.seek(0)
        for index in range(self.inventory.count):
            size = int.from_bytes(self.stream.read(8), "big")
            if not 0 < size <= self.limit:
                raise ValueError("Invalid recovery spool")
            data = self.stream.read(size)
            if len(data) != size:
                raise ValueError("Incomplete recovery spool")
            write(folder / name(index), data)


def verify(manifest, projection, read, decode, *, visit=None):
    """Stream each authenticated part, including any after a lookup match."""
    summary = manifest["chat_parts"]
    validate(summary)
    counts = projection.get("rows")
    if (projection.get("state") != "partitioned" or type(counts) is not dict
            or not set(counts) <= SECTIONS or any(type(n) is not int or n < 0 for n in counts.values())):
        raise ValueError("Invalid chat recovery counts")
    remaining = dict(counts)
    observed = Inventory()
    for index in range(summary["count"]):
        encoded = read(index)
        if type(encoded) is not bytes or not 0 < len(encoded) <= MAX_PART_BYTES:
            raise ValueError("Invalid chat recovery part size")
        observed.add(encoded)
        part = decode(encoded)
        if (type(part) is not dict or set(part) != {"operation_id", "index", "records"}
                or part["operation_id"] != manifest["operation_id"]
                or type(part["index"]) is not int or part["index"] != index
                or type(part["records"]) is not list or not part["records"]):
            raise ValueError("Wrong recovery checkpoint or part sequence")
        for row in part["records"]:
            if (type(row) is not list or len(row) != 2 or type(row[0]) is not str
                    or not remaining.get(row[0], 0) or type(row[1]) is not dict):
                raise ValueError("Invalid chat recovery record")
            remaining[row[0]] -= 1
            if visit is not None:
                visit(row[0], row[1])
    if any(remaining.values()) or observed.summary() != summary:
        raise ValueError("Incomplete or changed chat recovery parts")
