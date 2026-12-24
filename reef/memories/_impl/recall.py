"""Associations chosen by a member. Only eligible distinct events add weight."""

from collections import defaultdict
from itertools import groupby, islice
import unicodedata

from reef._foundation import digest
from . import sources


def normalize(topic):
    if type(topic) is not str or not topic.isprintable() or not 1 <= len(topic.strip()) <= 64:
        raise ValueError("A short topic is required")
    return unicodedata.normalize("NFKC", topic.strip()).casefold()


def terms(member, topics):
    if type(topics) is not list or not 1 <= len(topics) <= 16:
        raise ValueError("Use one to sixteen topics per request")
    return sorted({digest([member, normalize(topic)]) for topic in topics})


def _events(records):
    # Matching revisions arrive newest first. A corrected event replaces
    # earlier associations of the same record, including legacy edits that
    # omitted the link. The revisions themselves stay independently readable.
    latest = {}
    for item in records:
        identity = item["record_id"]
        if identity not in latest or "event_id" not in latest[identity]:
            latest[identity] = item
    records = latest.values()
    # Uncertain events contribute only once with the event they may repeat.
    groups = {}
    def root(event):
        while event != groups.setdefault(event, event):
            groups[event] = groups[groups[event]]
            event = groups[event]
        return event

    events = {item.get("event_id", item["record_id"]) for item in records}
    for item in records:
        event = item.get("event_id", item["record_id"])
        other = item.get("possible_repeat_of")
        if other in events:
            groups[root(event)] = root(other)
    minimum = len({root(event) for event in events})
    return minimum, len(events) - minimum


def find(store, db, member, topics, limit, *, perspectives=False):
    from . import practice
    from .influence import Perspective, VIEWS, reference
    view = Perspective(store, db, member)
    keys = terms(member, topics)
    categories, practice_by_key = {}, {}
    matches, groups, events, adjustments = defaultdict(list), defaultdict(list), {}, {}
    epoch, _ = store._source_state(db, member, ())
    if db.execute("PRAGMA user_version").fetchone()[0] >= 4:
        placeholders = ",".join("?" for term in keys)
        rows = db.execute(f"""SELECT t.record_id,t.revision,t.term FROM memory_terms t JOIN records r
            USING(member_id,record_id,revision) WHERE t.member_id=? AND t.term IN ({placeholders})
            AND r.withdrawn=0 ORDER BY t.rowid DESC""", (member, *keys))
        # A revision's terms are inserted together. Page by revision so a
        # boundary never forces a second body read, and verify every matched
        # term against the same immutable revision in this read transaction.
        revisions = ((key, [row["term"] for row in group]) for key, group in
                     groupby(rows, key=lambda row: (row["record_id"], row["revision"])))
        while page := list(islice(revisions, 64)):
            retained = store._records(db, member, ({"record_id": k, "revision": v} for (k, v), _ in page))
            _, observed = store._source_state(db, member, (entry["record"]["source"]["source_id"]
                for entry in retained.values() if entry["record"] and entry["record"]["source"]))
            for key, matched in page:
                record_id, _revision = key
                item = retained[key]["record"]
                if not item:
                    continue
                if item.get("influence") and not view.allowed(item):
                    continue
                scope = item.get("influence", {}).get("scope")
                if scope and not set(terms(member, scope)) <= set(keys):
                    continue
                source = item["source"]
                if source and sources.eligibility(source, observed.get(source["source_id"])) is not None:
                    continue
                if not set(matched).issubset(terms(member, item.get("topics", []))):
                    raise ValueError("Memory topic index does not match its revision")
                if key not in adjustments:
                    standing = view.standing(reference(item)) if item["kind"] in VIEWS else item["kind"]
                    if standing is None:
                        continue
                    adjustments[key] = 0
                    if item["kind"] in practice.ROUTINES:
                        practice_by_key[key] = practice.counts(view, item, topics)
                        adjustments[key] = practice.adjustment(practice_by_key[key])
                    if perspectives:
                        categories[key] = standing
                association = view.assignment(item) or item
                event = events.setdefault(key, {"record_id": record_id, **{name: association[name] for name in
                    ("event_id", "possible_repeat_of") if name in association}})
                for term in matched:
                    groups[term].append(event)
                    matches[key].append(term)
    counts = {term: _events(group)[0] for term, group in groups.items()}
    # The second occurrence adds 1/2, the third adds 1/6, and so on.
    strength = {term: 1 - 1 / n for term, n in counts.items()}
    ranked = sorted(events, key=lambda key: -(sum(1 + strength[t] for t in matches[key]) + adjustments[key]))
    if perspectives and len(ranked) > limit:
        first, rest = {}, []
        for key in ranked:
            if categories[key] in first:
                rest.append(key)
            else:
                first[categories[key]] = key
        ranked = [*first.values(), *rest]
    minimum, uncertain = _events(events.values())
    context = {key[1]: practice_by_key[key] for key in ranked[:limit] if key in practice_by_key}
    return {**({"practice": context} if perspectives else {}),
            "records": [{"record_id": k, "revision": v} for k, v in ranked[:limit]],
            "source_epoch": epoch, "head": store._collection(db, member)["head"],
            "minimum_events": minimum, "uncertain_events": uncertain,
            "complete": len(events) <= limit}
