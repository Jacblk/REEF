"""Bounded projection of critical records at one recovery checkpoint."""

import hashlib
import re
import shutil

from reef._foundation import canonical
from . import recovery_lifecycle


MAX_PART_BYTES = 1024**2
CHAT_FORMAT = "reef-critical-recovery-v2"
V3_FORMAT = "reef-critical-recovery-v3"
FORMAT = "reef-critical-recovery-v4"
SECTIONS = frozenset(("private", "groups", "memberships", "invitations", "operations", "wakes",
                      "group_delivery", "peer_chats", "offers", "offer_receipts", "closed_contacts", "published_contacts"))


V3_TABLES = {
    "configuration": ("connection_manifest",),
    "members": ("members", "operations", "display_names", "capacity_operations"),
    "brains": ("bindings", "operations", "permissions"),
    "habitats": ("allocations", "instances", "operations"),
    "memories": ("members", "records", "sources", "operations"),
    "core.accounts": ("accounts", "bindings", "operations"),
    "core.conversations": SECTIONS,
    "core.autonomy": ("policies", "streams", "operations"),
    "core.resources": ("grants", "dispatches", "operations", "rotation"),
    "core.service": ("operations",),
}
TABLES = {
    **V3_TABLES,
    "configuration": ("connection_manifest", "human_defaults", "member_connections"),
    "core.resources": (*V3_TABLES["core.resources"], "retained_obligations"),
    "core.humans": tuple(recovery_lifecycle.HUMANS),
    "core.lifecycle": tuple(recovery_lifecycle.LIFECYCLE),
}


def summary(manifest):
    return manifest.get("parts", manifest.get("chat_parts", {}))


def name(index, *, sealed=False, chat=False):
    return ("chat-" if chat else "part-") + f"{index:08d}." + ("sealed" if sealed else "json")


def check_members(root, fixed, count, *, sealed=False, staged=False, chat=False):
    """Require each contiguous ordinal once. Never open a manifest-supplied path."""
    found = 0
    required = set(fixed)
    for path in root.iterdir():
        # The inert view may have unrelated operator files. Never use any of
        # them as authority, recovery data or an extension of the part set.
        if staged and path.name not in required and not path.name.startswith(("chat-", "part-")):
            continue
        if path.is_symlink() or not path.is_file():
            raise ValueError("Unexpected recovery bundle member")
        if path.name in required:
            required.remove(path.name)
            continue
        match = re.fullmatch(r"(?:part|chat)-([0-9]{8,})\.(json|sealed)", path.name)
        if not match or int(match[1]) >= count or name(int(match[1]), sealed=sealed, chat=chat) != path.name:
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


def validate(summary, *, overhead=0, allow_empty=False):
    minimum = 0 if allow_empty else 1
    if (type(summary) is not dict or set(summary) != {"count", "bytes", "sha256"}
            or type(summary["count"]) is not int or type(summary["bytes"]) is not int
            or not minimum <= summary["count"] <= summary["bytes"]
            or summary["bytes"] > summary["count"] * (MAX_PART_BYTES + overhead)
            or type(summary["sha256"]) is not str or not re.fullmatch("[0-9a-f]{64}", summary["sha256"])):
        raise ValueError("Invalid recovery part inventory")


class Capture:
    """Spool projected records only. Keep one part in memory, without listing all parts."""

    def __init__(self, stream, parent, operation, limit, reserve):
        self.stream, self.parent = stream, parent
        self.operation, self.limit, self.reserve = operation, limit, reserve
        self.inventory = Inventory()
        self._buffer = bytearray()

    def sink(self, domain):
        return lambda table, row: self.emit(domain + "." + table, row)

    def emit(self, section, record):
        line = canonical([section, record]).encode("ascii")
        if len(self._buffer) + len(line) + 3 > self.limit:
            self.flush()
        if not self._buffer:
            header = canonical({"operation_id": self.operation, "index": self.inventory.count})
            self._buffer.extend(header[:-1].encode("ascii") + b',"records":[')
            if len(self._buffer) + len(line) + 3 > self.limit:
                raise ValueError("Recovery row exceeds part size")
        else:
            self._buffer.extend(b",")
        self._buffer.extend(line)

    def flush(self):
        if not self._buffer:
            return
        self._buffer.extend(b"]}")
        if shutil.disk_usage(self.parent).free < len(self._buffer) + self.reserve + 8:
            raise ValueError("Insufficient recovery capture space")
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


def _counts(payload, version):
    """Only fixed table names can select rows. Counts live in the signed sections."""
    remaining = {}
    domains = V3_TABLES if version == V3_FORMAT else TABLES
    for domain, tables in domains.items():
        block = payload
        for key in domain.split("."):
            block = block.get(key)
            if type(block) is not dict:
                raise ValueError("Invalid recovery projection")
        if domain == "memories" and block.get("state") in ("not_selected", "not_enabled"):
            if block.get("members") != []:
                raise ValueError("Unexpected selected memories")
            continue
        if domain.startswith("core.") and block.get("state") == "not_enabled":
            continue
        for table in tables:
            # Early conversation stores have no peer or invitation tables.
            n = block.get(table, 0 if domain == "core.conversations" else None)
            if type(n) is not int or n < 0:
                raise ValueError("Invalid recovery counts")
            remaining[domain + "." + table] = n
    return remaining


def memory_reference(value):
    if (type(value) is not dict or type(value.get("record_id")) is not str
            or not re.fullmatch("[0-9a-f]{32}", value["record_id"])
            or type(value.get("revision")) is not str or not re.fullmatch("[0-9a-f]{64}", value["revision"])):
        raise ValueError("Invalid recovery memory reference")
    return value["record_id"], value["revision"]


def _selected(collection):
    current, selection = collection.get("current"), collection.get("selection")
    if type(selection) is not list:
        raise ValueError("Invalid recovery memory selection")
    selected = {memory_reference(current)} if current is not None else set()
    for item in selection:
        if (type(item) is not dict or item.get("requirement") not in ("required", "optional")
                or item.get("mode") not in ("current", "exact")):
            raise ValueError("Invalid recovery selection entry")
        if item["mode"] == "exact":
            selected.add(memory_reference(item))
    return selected


class _Scope:
    """Verify each selected member, its operation sequence and the ordered scope."""

    def __init__(self):
        self.last = ""
        self.head = self.seen = self.count = 0
        self.hash = hashlib.sha256(b"[")
        self.references = set()
        self.sources = set()

    def _finish_member(self):
        if self.seen != self.head or self.references or self.sources:
            raise ValueError("Missing selected memory revision, source or receipt")

    def _record(self, row):
        ref = memory_reference(row.get("reference"))
        if ref not in self.references or type(row.get("withdrawn")) is not bool:
            raise ValueError("Unselected or duplicate recovery revision")
        self.references.remove(ref)
        if row["withdrawn"]:
            if row.get("body_omitted") is not True or "record" in row:
                raise ValueError("Withdrawn recovery revision contains a body")
            envelope = row
        else:
            envelope = row.get("record")
            if memory_reference(envelope) != ref or envelope.get("member_id") != self.last:
                raise ValueError("Recovery revision differs from the selection")
        source = envelope.get("source")
        if source is None:
            if row.get("personal") is not True or "source" not in envelope:
                raise ValueError("Missing memory source")
        elif type(source) is dict and type(source.get("source_id")) is str and source["source_id"]:
            self.sources.add(source["source_id"])
        else:
            raise ValueError("Invalid recovery memory source")

    def accept(self, section, row):
        if not section.startswith("memories."):
            return
        member = row.get("member_id")
        if section == "memories.members":
            self._finish_member()
            if (type(member) is not str or not re.fullmatch("[0-9a-f]{32}", member)
                    or member <= self.last or type(row.get("collection")) is not dict):
                raise ValueError("Invalid recovery member order")
            self.references = _selected(row["collection"])
            self.head = row["collection"].get("head")
            if type(self.head) is not int or self.head < 0:
                raise ValueError("Invalid recovery memory head")
            if self.last:
                self.hash.update(b",")
            self.hash.update(canonical(member).encode("ascii"))
            self.last, self.seen = member, 0
            self.count += 1
        elif not self.last or self.last != member:
            raise ValueError("Unscoped recovery memory")
        elif section == "memories.records":
            self._record(row)
        elif section == "memories.sources":
            source = row.get("source_id")
            if (type(source) is not str or source not in self.sources
                    or type(row.get("observation")) is not dict):
                raise ValueError("Unmatched recovery source")
            self.sources.remove(source)
        elif section == "memories.operations":
            self.seen += 1
            if (type(row.get("committed_head")) is not int or row["committed_head"] != self.seen
                    or row.get("operation_state") != "completed"):
                raise ValueError("Gap in recovery memory operations")

    def check(self, scope):
        self._finish_member()
        self.hash.update(b"]")
        if canonical(scope) != canonical({
                "count": self.count, "sha256": self.hash.hexdigest()}):
            raise ValueError("Incomplete memory scope or original operation history")


def verify(manifest, payload, read, decode, *, visit=None):
    """Read through the final part. A visitor's observations are provisional until return."""
    inventory = summary(manifest)
    legacy = manifest["format"] == CHAT_FORMAT
    validate(inventory, allow_empty=not legacy)
    scope = _Scope()
    if legacy:
        projection = payload["core"].get("conversations")
        counts = projection.get("rows") if type(projection) is dict else None
        if (type(counts) is not dict or projection.get("state") != "partitioned"
                or not set(counts) <= SECTIONS or any(type(n) is not int or n < 0 for n in counts.values())):
            raise ValueError("Invalid chat recovery counts")
        remaining = dict(counts)
    else:
        remaining = _counts(payload, manifest["format"])
    observed = Inventory()
    for index in range(inventory["count"]):
        encoded = read(index)
        if type(encoded) is not bytes or not 0 < len(encoded) <= MAX_PART_BYTES:
            raise ValueError("Invalid recovery part size")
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
                raise ValueError("Invalid recovery record")
            remaining[row[0]] -= 1
            section = "core.conversations." + row[0] if legacy else row[0]
            scope.accept(section, row[1])
            if visit is not None:
                visit(section, row[1])
    if not legacy:
        scope.check(manifest["authorized_members"])
    if any(remaining.values()) or observed.summary() != inventory:
        raise ValueError("Incomplete or changed recovery parts")
