"""Member decisions about exact revisions. Retention and adoption are independent."""

import json

from reef._foundation import digest
from . import practice, recall, sources, trials


VIEWS = {"judgment", "preference", "habit", "interest", "value", "goal", "explanation"}
RELATIONS = {"correction", "supplement", "coexistence", "replacement", "qualification", "uncertainty"}
CERTAINTY = {"unknown", "possible", "likely", "certain"}
STANDINGS = {"considering", "adopted", "historical"}


def reference(record):
    return {"record_id": record["record_id"], "revision": record["revision"]}


def _history_id(member, ref):
    # An exact view has its own immutable sequence, separate from the view's
    # body. A tombstone at the tip must never reactivate an earlier decision.
    return digest(["member-standing", member, ref])[:32]


def validate_views(store, changes):
    seen = set()
    for decision in changes:
        if (type(decision) is not dict or set(decision) - {"reason"} != {"reference", "standing"}
                or decision["standing"] not in STANDINGS):
            raise ValueError("Choose a standing for one exact view")
        ref = store._reference(decision["reference"])
        if ref["revision"] in seen:
            raise ValueError("Conflicting standings")
        seen.add(ref["revision"])
        if "reason" in decision:
            reason = decision["reason"]
            if (type(reason) is not dict or set(reason) != {"body", "certainty"}
                    or type(reason["body"]) is not str or not reason["body"].strip()
                    or len(reason["body"].encode()) > 4096 or reason["certainty"] not in CERTAINTY):
                raise ValueError("An explicit reason requires the member's own words and certainty")


def validate(store, record, *, retained):
    kind = record["kind"]
    fields = record.get("influence", {})
    if type(fields) is not dict:
        raise ValueError("Invalid influence fields")
    if kind == "change":
        if (not retained or set(fields) != {"target", "recorded_ns", "head"}
                or record["body"] not in STANDINGS or type(fields["recorded_ns"]) is not int
                or type(fields["head"]) is not int):
            raise ValueError("Only a member decision can create a change")
        store._reference(fields["target"])
    elif kind == "relationship":
        if (set(fields) - {"depends_on", "scope"} != {"earlier", "later", "relation"}
                or fields["relation"] not in RELATIONS
                or store._reference(fields["earlier"]) == store._reference(fields["later"])):
            raise ValueError("Relate two distinct views explicitly")
    elif kind == "explanation":
        required = {"target", "origin", "certainty"}
        if retained:
            required.update(("recorded_ns", "timing"))
            if (type(fields["recorded_ns"]) is not int or fields["timing"] not in {"at_change", "retrospective"}
                    or fields["timing"] == "at_change" and fields["origin"] != "member"):
                raise ValueError("Invalid attribution")
        if (set(fields) - {"depends_on", "scope"} != required
                or fields["origin"] not in {"member", "model", "program"} or fields["certainty"] not in CERTAINTY):
            raise ValueError("Attribute the explanation separately from the change")
        store._reference(fields["target"])
    elif kind in practice.KINDS:
        practice.validate(store, record, fields, retained)
    elif set(fields) - {"depends_on", "cue", "scope", "learning"}:
        raise ValueError("Unsupported influence fields")
    if "learning" in fields and (kind not in practice.ROUTINES or fields["learning"] not in {"automatic", "confirm"}):
        raise ValueError("Invalid learning policy")
    if "depends_on" in fields:
        refs = fields["depends_on"]
        if type(refs) is not list or not 1 <= len(refs) <= 16:
            raise ValueError("Supply exact content or context dependencies")
        for ref in refs:
            store._reference(ref)
    if "cue" in fields:
        cue = fields["cue"]
        if type(cue) is not str or not cue.strip() or len(cue.encode()) > 256:
            raise ValueError("A cue must fit in 256 bytes")
    if "scope" in fields:
        recall.terms("", fields["scope"])


def dependencies(record):
    fields = record.get("influence", {})
    yield from fields.get("depends_on", ())
    yield from fields.get("trials", ())
    if record["kind"] == "relationship":
        yield fields["earlier"]
        yield fields["later"]
    if record["kind"] in practice.KINDS or record["kind"] in {"change", "explanation"}:
        yield fields["target"]
        if "alternative" in fields:
            yield fields["alternative"]


def _reverse(member, ref):
    return "dependency:" + digest([member, ref])


def indexes(member, record):
    keys = {_reverse(member, ref) for ref in dependencies(record)}
    if record["kind"] == "trial":
        keys.update("trial:" + digest([member, record["influence"][name]])
                    for name in ("target", "alternative") if name in record["influence"])
    if record.get("topics"):
        keys.update(recall.terms(member, record["topics"]))
    return sorted(keys)


class Perspective:
    """Read permitted facts in one member's transaction, never across heads."""

    def __init__(self, store, db, member):
        self.store, self.db, self.member = store, db, member
        self.cache = {}
        self.now = store.clock()

    def _source_allowed(self, record):
        source = record["source"]
        if source:
            _, observed = self.store._source_state(self.db, self.member, [source["source_id"]])
            if sources.eligibility(source, observed.get(source["source_id"])) is not None:
                return False
        return True

    def allowed(self, record):
        return self._source_allowed(record) and all(self.fetch(ref) for ref in dependencies(record))

    def fetch(self, ref):
        # Walk the dependency DAG iteratively so long chains do not depend on
        # Python's recursion limit. Only earlier committed revisions can be linked.
        stack = [(ref, None)]
        while stack:
            item, pending = stack.pop()
            key = (item["record_id"], item["revision"])
            if pending:
                if all(self.cache.get((link["record_id"], link["revision"])) for link in dependencies(pending)):
                    self.cache[key] = pending
                continue
            if key in self.cache:
                continue
            self.cache[key] = None
            row = self.store._records(self.db, self.member, [item]).get(key)
            if row and not row["withdrawn"] and row["record"] and self._source_allowed(row["record"]):
                stack.append((item, row["record"]))
                stack.extend((link, None) for link in dependencies(row["record"]))
        return self.cache[(ref["record_id"], ref["revision"])]

    def _linked(self, ref, *, trials_only=False):
        if self.db.execute("PRAGMA user_version").fetchone()[0] < 4:
            return
        term = "trial:" + digest([self.member, ref]) if trials_only else _reverse(self.member, ref)
        yield from self.db.execute("SELECT record_id, revision FROM memory_terms "
            "WHERE member_id=? AND term=? ORDER BY rowid", (self.member, term))

    def related(self, ref, *, trials_only=False):
        for row in self._linked(ref, trials_only=trials_only):
            item = self.fetch(row)
            if item and ref in dependencies(item):
                yield item

    def dependents(self, ref):
        queue, seen = [ref], set()
        for current in queue:
            # An unavailable intermediary can still be the reason a required
            # descendant is held. Separate control accounting from disclosure.
            for record in self._linked(current):
                if record["revision"] not in seen:
                    seen.add(record["revision"])
                    queue.append(reference(record))
        return queue[1:]

    def _latest(self, identity):
        return self.db.execute("SELECT record_id, revision, envelope FROM records "
            "WHERE member_id=? AND record_id=? ORDER BY rowid DESC LIMIT 1", (self.member, identity)).fetchone()

    def prepare(self, proposed, arguments):
        updates, attempts = set(), set()
        pending = {d["reference"]["revision"]: d["standing"] for d in arguments.get("views", ())}
        prepared = []
        for record in proposed:
            row = self._latest(record["record_id"])
            if row and json.loads(row["envelope"]).get("kind") == "change":
                raise ValueError("Standing histories are reserved")
            item = self._prepare_record(record)
            info = item.get("influence", {})
            if item["kind"] == "trial_update":
                trial = info["target"]["revision"]
                if trial in updates:
                    raise ValueError("Only one adjustment per trial in an atomic group")
                updates.add(trial)
            elif item["kind"] == "choice":
                attempts.update(t["revision"] for t in info.get("trials", ()))
            elif item["kind"] == "relationship" and info["relation"] == "replacement":
                for side, needed in (("earlier", "historical"), ("later", "adopted")):
                    ref = info[side]
                    if pending.get(ref["revision"], self.standing(ref)) != needed:
                        raise ValueError("A replacement needs the corresponding explicit standings")
            prepared.append(item)
        if updates & attempts:
            raise ValueError("Adjust the trial separately from the practice")
        return prepared

    def _prepare_record(self, record):
        if not all(self.fetch(ref) for ref in dependencies(record)):
            raise ValueError("Unavailable dependency")
        if record["kind"] in practice.KINDS:
            practice.check(self, record)
            stamped = practice.stamp(self, record)
        elif record["kind"] == "explanation":
            details = record["influence"]
            if self.fetch(details["target"])["kind"] != "change":
                raise ValueError("An explanation needs a change of mind")
            stamped = {**details, "timing": "retrospective", "recorded_ns": self.now}
        else:
            if record["kind"] == "relationship" and any(
                    self.fetch(record["influence"][side])["kind"] not in VIEWS for side in ("earlier", "later")):
                raise ValueError("Only views have these relationships")
            return record
        fields = {k: v for k, v in record.items() if k not in {"member_id", "revision"}}
        return self.store._record({**fields, "influence": stamped}, self.member, retained=True)

    def standing(self, ref):
        row = self._latest(_history_id(self.member, ref))
        if row is None:
            return "considering"
        change = self.fetch(row)
        if change and change["kind"] == "change" and change["influence"]["target"] == ref:
            return change["body"]
        # Never revive an older position or attribute a new one on key loss.
        return None

    def guidance(self, record):
        if record["kind"] == "trial":
            return {"trial": trials.progress(self, record)}
        if record["kind"] in VIEWS:
            guidance = {"standing": self.standing(reference(record))}
            if record["kind"] in practice.ROUTINES:
                guidance.update(practice.counts(self, record))
            return guidance
        return {}

    def changes(self, arguments, record, head):
        decisions = list(arguments.get("views", ()))
        if arguments.get("adopt") and record["kind"] in VIEWS:
            decisions.append({"reference": reference(record), "standing": "adopted"})
        results, reasons = [], []
        for decision in decisions:
            ref, standing = decision["reference"], decision["standing"]
            target = record if arguments.get("adopt") else self.fetch(ref)
            if (not target or target["kind"] not in VIEWS
                    or standing == "historical" and self.standing(ref) != "adopted"):
                raise ValueError("The requested change is unavailable")
            identity = _history_id(self.member, ref)
            prior = self._latest(identity)
            if prior and json.loads(prior["envelope"]).get("kind", "change") != "change":
                raise ValueError("Standing history conflicts with an existing record")
            change = {"record_id": identity, "kind": "change",
                      "body": standing, "source": None, "influence": {
                          "target": ref, "recorded_ns": self.now, "head": head}}
            results.append(self.store._record(change, self.member, retained=True))
            if "reason" in decision:
                reason = decision["reason"]
                explanation = {"record_id": digest(["reason", results[-1]["revision"]])[:32],
                    "kind": "explanation", "body": reason["body"], "influence": {
                        "target": reference(results[-1]), "origin": "member", "certainty": reason["certainty"],
                        "timing": "at_change", "recorded_ns": self.now}}
                reasons.append(self.store._record(explanation, self.member, retained=True))
        return results, reasons
