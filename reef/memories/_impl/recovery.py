"""Selected ordinary memory custody without chat bodies or unselected content."""

from contextlib import contextmanager
from dataclasses import asdict
import json
import re

from reef._foundation import canonical, recovery_read
from reef.capabilities import Context
from reef.memories.contracts import OrdinaryMemoryProfile
from . import sources


MAX_ROWS = 65536
MAX_ROW_BYTES = 262144
MAX_BYTES = 64 * 1048576


def _decode(value):
    if type(value) is not str or len(value.encode("utf-8")) > MAX_ROW_BYTES:
        raise ValueError("Memory recovery row exceeds its finite export budget")
    return json.loads(value)


def _count(database, table, limit, member=None):
    suffix, parameters = ("", ()) if member is None else (" WHERE member_id=?", (member,))
    count = database.execute("SELECT COUNT(*) FROM " + table + suffix, parameters).fetchone()[0]
    if count > limit:
        raise ValueError("Memory recovery exceeds its configured row capacity")
    return count


def _collection(store, database, member, profile):
    row = database.execute("SELECT head,current_ref,initial_refs FROM collections WHERE member_id=?",
                           (member,)).fetchone()
    if row is None:
        return {"head": 0, "current": None, "selection": []}
    if type(row["head"]) is not int or not 1 <= row["head"] <= profile.max_member_operations:
        raise ValueError("Invalid memory collection head")
    current, selection = _decode(row["current_ref"]), _decode(row["initial_refs"])
    if current is not None:
        current = store._reference(current)
    if type(selection) is not list or len(selection) > profile.max_member_records + 1:
        raise ValueError("Invalid memory recovery selection")
    return {"head": row["head"], "current": current, "selection": store._selection(selection)}


def _selected(store, database, member, collection):
    references = {}
    for reference in ([collection["current"]] + [
            {name: item[name] for name in ("record_id", "revision")}
            for item in collection["selection"] if item["mode"] == "exact"]):
        if reference is not None:
            references[(reference["record_id"], reference["revision"])] = reference
    records, observations = [], {}
    for key, reference in sorted(references.items()):
        row = database.execute("SELECT envelope,withdrawn FROM records WHERE member_id=? "
            "AND record_id=? AND revision=?", (member, *key)).fetchone()
        if row is None or row["withdrawn"] not in (0, 1):
            raise ValueError("Selected memory revision is not faithfully covered")
        record = _decode(row["envelope"])
        if type(record) is not dict or set(record) != {
                "member_id", "record_id", "revision", "kind", "body", "source"}:
            raise ValueError("Unknown selected memory envelope")
        checked = store._record({name: record[name] for name in (
            "record_id", "kind", "body", "source")}, member)
        if checked != record or (record["record_id"], record["revision"]) != key:
            raise ValueError("Selected memory revision does not match its identity")
        if reference == collection["current"] and record["kind"] != "self_description":
            raise ValueError("Current memory is not a self-description")
        source = sources.reference(record["source"], ordinary=True)
        source_id = source["source_id"]
        if source_id not in observations:
            observed = database.execute("SELECT observation FROM sources WHERE member_id=? AND source_id=?",
                                        (member, source_id)).fetchone()
            if observed is None:
                raise ValueError("Selected memory source custody is not covered")
            observations[source_id] = sources.observation(source_id, _decode(observed[0]), ordinary=True)
        retained = {"reference": reference, "withdrawn": bool(row["withdrawn"])}
        if row["withdrawn"]:
            retained.update(member_id=member, kind=record["kind"], source=source, body_omitted=True)
        else:
            retained["record"] = record
        records.append(retained)
    return records, [{"source_id": key, "observation": value} for key, value in sorted(observations.items())]


def _operations(database, member, head):
    result, heads = [], set()
    for row in database.execute("SELECT operation_id,arguments_hash,receipt FROM operations "
                                "WHERE member_id=? ORDER BY operation_id", (member,)):
        receipt = _decode(row["receipt"])
        committed = receipt.get("committed_head") if type(receipt) is dict else None
        if (re.fullmatch(r"[0-9a-f]{32}", row["operation_id"]) is None
                or re.fullmatch(r"[0-9a-f]{64}", row["arguments_hash"]) is None
                or type(committed) is not int or not 1 <= committed <= head or committed in heads
                or receipt.get("operation_state") != "completed"):
            raise ValueError("Invalid original memory operation metadata")
        heads.add(committed)
        result.append({"operation_id": row["operation_id"], "arguments_hash": row["arguments_hash"],
                       "operation_state": "completed", "committed_head": committed})
    if len(heads) != head:
        raise ValueError("Original memory operation coverage is incomplete")
    return result


def _member(store, database, context, profile):
    member = context.principal
    _count(database, "records", profile.max_member_records, member)
    _count(database, "sources", profile.max_member_records, member)
    _count(database, "operations", profile.max_member_operations, member)
    collection = _collection(store, database, member, profile)
    records, observations = _selected(store, database, member, collection)
    row = database.execute("SELECT epoch FROM source_epochs WHERE member_id=?", (member,)).fetchone()
    epoch = row[0] if row is not None else 0
    if type(epoch) is not int or epoch < 0 or observations and epoch == 0:
        raise ValueError("Invalid memory source custody epoch")
    return {"member_id": member, "collection": collection, "source_epoch": epoch,
            "records": records, "sources": observations,
            "operations": _operations(database, member, collection["head"])}


@contextmanager
def snapshot(store, contexts, *, export_authorize=None):
    if not store.ordinary:
        raise ValueError("Synthetic memory custody is outside recovery coverage")
    if type(contexts) not in (list, tuple) or not 1 <= len(contexts) <= MAX_ROWS:
        raise ValueError("Explicit bounded member contexts are required")
    if export_authorize is not None and not callable(export_authorize):
        raise ValueError("A trusted callable export authority is required")
    contexts = tuple(contexts)

    def allowed(context):
        if export_authorize is None:
            return store._allowed(context, "recovery_export", {}, None)
        try:
            return (isinstance(context, Context)
                    and re.fullmatch(r"[0-9a-f]{32}", context.principal) is not None
                    and context.scope == store.config["scope"]
                    and export_authorize(context) is True)
        except Exception:
            return False

    def authorized():
        if not all(allowed(item) for item in contexts):
            raise PermissionError("Memory recovery requires each member's current export authority")

    authorized()
    if len({item.principal for item in contexts}) != len(contexts):
        raise ValueError("Duplicate memory recovery member context")
    with recovery_read(store.path) as database:
        authorized()
        if database.execute("PRAGMA user_version").fetchone()[0] != 3:
            raise ValueError("Unknown ordinary memory recovery schema")
        config = _decode(database.execute("SELECT value FROM configuration WHERE singleton=1").fetchone()[0])
        if config != store.config or set(config) != {"format", "scope", "profile"}:
            raise ValueError("Memory recovery configuration changed")
        profile = OrdinaryMemoryProfile(**config["profile"])
        if config["format"] != "reef-ordinary-memories-v1" or asdict(profile) != config["profile"]:
            raise ValueError("Ordinary memory custody must be explicit and finite")
        rows = sum(_count(database, table, limit) for table, limit in (
            ("records", profile.max_records), ("sources", profile.max_records),
            ("operations", profile.max_operations), ("collections", profile.max_operations),
            ("source_epochs", profile.max_records)))
        if rows > MAX_ROWS:
            raise ValueError("Memory recovery exceeds its finite row budget")
        value = {"format": "reef-ordinary-memory-recovery-v1", "scope": config["scope"],
                 "config": config, "coverage": "selected_content_and_original_operation_metadata",
                 "members": []}
        encoded_size = len(canonical(value).encode("ascii"))
        for context in sorted(contexts, key=lambda item: item.principal):
            member = _member(store, database, context, profile)
            encoded_size += len(canonical(member).encode("ascii")) + 1
            if encoded_size > MAX_BYTES:
                raise ValueError("Memory recovery exceeds its finite export budget")
            value["members"].append(member)
        authorized()
        yield value
        authorized()
