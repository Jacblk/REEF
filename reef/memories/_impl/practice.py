"""Practice affects accessibility. A choice never establishes endorsement."""

from . import recall, trials


ROUTINES = {"habit", "preference"}
KINDS = {"choice", "trial", "trial_update"}


def validate(store, record, fields, retained):
    fields = dict(fields)
    if retained:
        if type(fields.pop("recorded_ns")) is not int:
            raise ValueError("A recording time is required")
        if record["kind"] == "choice":
            for trial in fields.pop("trials", []):
                store._reference(trial)
    store._reference(fields["target"])
    if "alternative" in fields:
        store._reference(fields["alternative"])
        if fields["alternative"] == fields["target"]:
            raise ValueError("A different routine is required")
    if record["kind"] != "choice":
        return trials.validate(store, record["kind"], fields)
    allowed = {"target", "alternative", "outcome", "situation", "confirmed", "depends_on", "started_ns"}
    if ("event_id" not in record or fields["outcome"] not in {"followed", "departed", "blocked", "unknown"}
            or "alternative" in fields and fields["outcome"] != "departed"
            or type(fields.get("confirmed", False)) is not bool or set(fields) - allowed):
        raise ValueError("Specify an actual choice or a missed opportunity")
    if "situation" in fields:
        recall.terms("", fields["situation"])
    if "started_ns" in fields and (type(fields["started_ns"]) is not int or fields["started_ns"] < 0):
        raise ValueError("Invalid practice start")


def check(view, record):
    fields = record["influence"]
    if record["kind"] == "trial_update":
        return trials.check_update(view, fields)
    if record["kind"] == "trial" and fields["measure"] == "calendar" and fields["limit"] <= view.now:
        raise ValueError("A calendar trial needs a future end")
    if fields.get("started_ns", 0) > view.now:
        raise ValueError("Practice cannot start in the future")
    for name in ("target", "alternative"):
        if name in fields:
            routine = view.fetch(fields[name])
            if routine["kind"] not in ROUTINES:
                raise ValueError("Expected a habit or preference")
            scope = routine.get("influence", {}).get("scope", [])
            situation = fields.get("situation", fields.get("scope", []))
            if not matches(scope, situation):
                raise ValueError("Choice is outside the routine's scope")


def stamp(view, record):
    fields = {**record["influence"], "recorded_ns": view.now}
    if record["kind"] == "choice" and fields["outcome"] in {"followed", "departed"}:
        situation = {recall.normalize(s) for s in fields.get("situation", [])}
        active = list(trials.matching(view, fields, situation))
        if len(active) > 16:
            raise ValueError("Too many overlapping trials for one choice")
        if active:
            fields["trials"] = active
    return fields


def matches(scope, situation):
    return {recall.normalize(s) for s in scope} <= {recall.normalize(s) for s in situation}


def counts(view, record, situation=None):
    """Only distinct eligible occasions contribute. Conflicting accounts stay open."""
    ref = {"record_id": record["record_id"], "revision": record["revision"]}
    manual = record.get("influence", {}).get("learning") == "confirm"
    events = {}
    choices = {item["record_id"]: item for item in view.related(ref) if item["kind"] == "choice"}
    for choice in choices.values():
        fields = choice["influence"]
        if (fields["outcome"] not in {"followed", "departed"}
                or manual and not fields.get("confirmed")
                or situation is not None and not matches(fields.get("situation", []), situation)):
            continue
        if ref == fields["target"]:
            direction = fields["outcome"]
        elif ref == fields.get("alternative"):
            direction = "followed"
        else:
            continue
        event = choice["event_id"]
        if "possible_repeat_of" in choice:
            continue
        if any(view.fetch(t)["influence"].get("policy", "hold") == "hold" for t in fields.get("trials", ())):
            direction = None
        events[event] = direction if events.get(event, direction) == direction else None
    return {name: sum(value == name for value in events.values()) for name in ("followed", "departed")}


def adjustment(data):
    positive, negative = data["followed"], data["departed"]
    return (positive - negative) / (1 + positive + negative)
