"""Selected ordinary memory custody without chat bodies or unselected content."""

from contextlib import contextmanager
import json
import re

from reef._foundation import recovery_read, recovery_rows
from reef.capabilities import Context
from reef.memories.contracts import OrdinaryMemoryProfile
from . import capacity, sources, storage_leases


MAX_ROW_BYTES = 262144


def _decode(value):
    if type(value) is not str or len(value.encode("utf-8")) > MAX_ROW_BYTES:
        raise ValueError("Memory recovery row exceeds its finite export budget")
    return json.loads(value)


def _collection(store, database, member):
    row = database.execute("SELECT head,current_ref,initial_refs FROM collections WHERE member_id=?",
                           (member,)).fetchone()
    if row is None:
        return {"head": 0, "current": None, "selection": []}
    if type(row["head"]) is not int or row["head"] < 1:
        raise ValueError("Invalid memory collection head")
    current, selection = _decode(row["current_ref"]), _decode(row["initial_refs"])
    if current is not None:
        current = store._reference(current)
    if type(selection) is not list or len(selection) > 32:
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
        envelope = _decode(row["envelope"])
        if isinstance(envelope, dict) and "key_id" in envelope:
            if store.keys is None:
                raise ValueError("Selected memory key custody unavailable")
            record = store.keys.read(envelope)
        else:
            record = envelope
        if type(record) is not dict or set(record) - {"event_id", "possible_repeat_of", "topics", "influence"} != {
                "member_id", "record_id", "revision", "kind", "body", "source"}:
            raise ValueError("Unknown selected memory envelope")
        checked = store._record({k: v for k, v in record.items() if k not in {"member_id", "revision"}}, member, retained=True)
        if checked != record or (record["record_id"], record["revision"]) != key:
            raise ValueError("Selected memory revision does not match its identity")
        if reference == collection["current"] and record["kind"] != "self_description":
            raise ValueError("Current memory is not a self-description")
        source = record["source"]
        if source is not None:
            source = sources.reference(record["source"], ordinary=True)
            source_id = source["source_id"]
            if source_id not in observations:
                observed = database.execute("SELECT observation FROM sources WHERE member_id=? AND source_id=?",
                                            (member, source_id)).fetchone()
                if observed is None:
                    raise ValueError("Selected memory source custody is not covered")
                observations[source_id] = sources.observation(source_id, _decode(observed[0]), ordinary=True)
        retained = {"reference": reference, "withdrawn": bool(row["withdrawn"])}
        if source is None:
            retained["personal"] = True
        if row["withdrawn"]:
            retained.update(member_id=member, kind=record["kind"], source=source, body_omitted=True)
        else:
            retained["record"] = envelope
        records.append(retained)
    return records, [{"source_id": key, "observation": value} for key, value in sorted(observations.items())]


def _operation_head(value):
    receipt = _decode(value)
    return receipt.get("committed_head") if type(receipt) is dict else None


def _operations(database, member, head):
    # Let SQLite sort rather than keeping an ever-growing set of heads.
    # The Python function also works on SQLite builds without JSON extensions.
    database.create_function("recovery_head", 1, _operation_head)
    count = 0
    for row in database.execute("SELECT operation_id,arguments_hash,receipt FROM operations "
                                "WHERE member_id=? ORDER BY recovery_head(receipt)", (member,)):
        receipt = _decode(row["receipt"])
        committed = receipt.get("committed_head") if type(receipt) is dict else None
        count += 1
        if (re.fullmatch(r"[0-9a-f]{32}", row["operation_id"]) is None
                or re.fullmatch(r"[0-9a-f]{64}", row["arguments_hash"]) is None
                or type(committed) is not int or committed != count or count > head
                or receipt.get("operation_state") != "completed"):
            raise ValueError("Invalid original memory operation metadata")
        yield {"operation_id": row["operation_id"], "arguments_hash": row["arguments_hash"],
               "operation_state": "completed", "committed_head": committed}
    if count != head:
        raise ValueError("Original memory operation coverage is incomplete")


def _member(store, database, context, profile):
    member = context.principal
    usage = capacity.verified(database, member)
    if usage.used + usage.emergency > profile.max_member_bytes + usage.extra:
        raise ValueError("Memory exceeds member capacity")
    collection = _collection(store, database, member)
    records, observations = _selected(store, database, member, collection)
    row = database.execute("SELECT epoch FROM source_epochs WHERE member_id=?", (member,)).fetchone()
    epoch = row[0] if row is not None else 0
    if type(epoch) is not int or epoch < 0 or observations and epoch == 0:
        raise ValueError("Invalid memory source custody epoch")
    storage = {}
    lease = storage_leases.current(database, member)
    if usage.extra or usage.emergency or lease:
        storage["storage"] = {"extra_bytes": usage.extra, "emergency_bytes": usage.emergency,
                              "lease": lease}
    return {"member_id": member, "collection": collection, "source_epoch": epoch, **storage,
            "records": records, "sources": observations,
            "operations": _operations(database, member, collection["head"])}


@contextmanager
def snapshot(store, contexts, *, export_authorize=None, emit=None, defer=False):
    if not store.ordinary:
        raise ValueError("Synthetic memory custody is outside recovery coverage")
    if type(contexts) not in (list, tuple) or not contexts:
        raise ValueError("Explicit member contexts are required")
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
        if database.execute("PRAGMA user_version").fetchone()[0] not in (3, 4, 5):
            raise ValueError("Unknown ordinary memory recovery schema")
        config = _decode(database.execute("SELECT value FROM configuration WHERE singleton=1").fetchone()[0])
        if config != store.config or set(config) != {"format", "scope", "profile"}:
            raise ValueError("Memory recovery configuration changed")
        profile = OrdinaryMemoryProfile.from_config(config["profile"])
        if config["format"] != "reef-ordinary-memories-v1" or profile != store.profile:
            raise ValueError("Ordinary memory custody must be explicit and finite")

        def project():
            authorized()
            total = capacity.verified(database)
            if total.used + total.emergency > profile.max_bytes:
                raise ValueError("Memory exceeds pool capacity")
            value = {"format": "reef-ordinary-memory-recovery-v1", "scope": config["scope"],
                     "config": config, "coverage": "selected_content_and_original_operation_metadata",
                     "members": []}
            sections = ("records", "sources", "operations")
            if emit is not None:
                value.update(dict.fromkeys(("members", *sections), 0))
            for context in sorted(contexts, key=lambda item: item.principal):
                member = _member(store, database, context, profile)
                if emit is None:
                    member["operations"] = list(member["operations"])
                    value["members"].append(member)
                    continue
                emit("members", {key: data for key, data in member.items() if key not in sections})
                value["members"] += 1
                for key in sections:
                    rows = (dict(item, member_id=context.principal) for item in member[key])
                    value[key] += recovery_rows(key, rows, emit)
            authorized()
            return value

        yield project if defer else project()
        authorized()
