"""Member-declared trials, using only the chosen clock and eligible practice."""

from itertools import chain

from reef._foundation import digest
from . import recall

DAY = 86_400_000_000_000
LIMITED = {"calendar", "active_ns", "days", "attempts"}


def validate(store, kind, fields):
    allowed = {"target", "depends_on"}
    if kind == "trial":
        allowed.update(("measure", "alternative", "scope", "policy"))
        measure = fields["measure"]
        if measure in LIMITED:
            allowed.add("limit")
            if measure == "days":
                allowed.add("utc_offset_minutes")
                offset = fields.get("utc_offset_minutes", 0)
                if type(offset) is not int or not -720 <= offset <= 840:
                    raise ValueError("Invalid practice day offset")
        elif measure == "event":
            allowed.add("event")
            recall.normalize(fields["event"])
        elif measure != "open":
            raise ValueError("Unknown trial measure")
        if fields.get("policy", "hold") not in {"hold", "evolve"}:
            raise ValueError("Invalid trial policy")
    else:
        allowed.add("action")
        if fields["action"] == "extend":
            allowed.add("limit")
        elif fields["action"] == "event":
            allowed.add("event")
            recall.normalize(fields["event"])
        elif fields["action"] != "end":
            raise ValueError("Unknown trial adjustment")
    if "limit" in allowed and (type(fields["limit"]) is not int or not 1 <= fields["limit"] < 2**63):
        raise ValueError("A positive trial limit is required")
    if set(fields) - allowed:
        raise ValueError("Unexpected trial fields")


def _duration(intervals):
    total = high = 0
    for start, end in sorted(intervals):
        total += max(0, end - max(start, high))
        high = max(high, end)
    return total


def _attempt(trial, choice):
    fields = choice["influence"]
    if fields["outcome"] not in {"followed", "departed"} or "possible_repeat_of" in choice:
        return False
    if "alternative" in trial:
        chosen = fields["target"] if fields["outcome"] == "followed" else fields.get("alternative")
        return chosen == trial["alternative"]
    return fields["target"] == trial["target"]


def _completion(member, ref):
    return (member, "ended:" + digest([member, ref]), ref["record_id"], ref["revision"])


def closed(db, member, ref):
    return db.execute("SELECT 1 FROM memory_terms WHERE member_id=? AND term=? AND record_id=? AND revision=?",
                      _completion(member, ref)).fetchone() is not None


def completions(view, fresh):
    # The lifecycle effect belongs to the trial. No practice text or reference
    # is retained in it, even when the member later forgets the last attempt.
    candidates = {}
    for item in fresh:
        fields = item.get("influence", {})
        if item["kind"] == "trial_update":
            candidates[fields["target"]["revision"]] = fields["target"]
        elif item["kind"] == "choice":
            candidates.update((r["revision"], r) for r in fields.get("trials", ()))
    for ref in candidates.values():
        trial = view.fetch(ref)
        if not progress(view, trial, fresh)["active"]:
            yield _completion(view.member, ref)


def progress(view, trial, fresh=()):
    fields = trial["influence"]
    measure, limit = fields["measure"], fields.get("limit")
    attempts, days, intervals = set(), [], []
    offset = fields.get("utc_offset_minutes", 0) * 60_000_000_000
    ref = {name: trial[name] for name in ("record_id", "revision")}
    ended = closed(view.db, view.member, ref)
    # A newer account of the same choice corrects one attempt.
    choices = {}
    for item in chain(view.related(ref), fresh):
        if item["kind"] == "choice":
            choices[item["record_id"]] = item
            continue
        info = item.get("influence", {})
        if item["kind"] == "trial_update" and info["target"] == ref:
            if info["action"] == "extend":
                limit = info["limit"]
            else:
                ended = True
    for item in choices.values():
        info = item["influence"]
        if ref in info.get("trials", []) and _attempt(fields, item):
            attempts.add(item["event_id"])
            end = info["recorded_ns"]
            start = max(fields["recorded_ns"], info.get("started_ns", end))
            if start < end:
                intervals.append((start, end))
                days.append(((start + offset) // DAY, (end - 1 + offset) // DAY + 1))
            else:
                day = (end + offset) // DAY
                days.append((day, day + 1))
    done = {"calendar": view.now, "active_ns": _duration(intervals), "days": _duration(days),
            "attempts": len(attempts)}.get(measure)
    # A calendar deadline changes context only when crossed. A ticking clock
    # would invalidate the projection between preparation and final admission.
    return {"measure": measure, "progress": None if measure == "calendar" else done, "limit": limit,
            "active": not ended and (limit is None or done < limit)}


def check_update(view, fields):
    trial = view.fetch(fields["target"])
    if trial["kind"] != "trial":
        raise ValueError("Only trials can be adjusted")
    state = progress(view, trial)
    if not state["active"]:
        raise ValueError("The trial has ended")
    if fields["action"] == "extend" and (state["limit"] is None or fields["limit"] <= state["limit"]):
        raise ValueError("The limit must increase")
    if fields["action"] == "event" and fields["event"] != trial["influence"].get("event"):
        raise ValueError("The event does not match the trial")


def matching(view, fields, situation):
    seen = set()
    for key in ("target", "alternative"):
        if key not in fields:
            continue
        for trial in view.related(fields[key], trials_only=True):
            if trial["kind"] != "trial" or trial["revision"] in seen:
                continue
            info = trial["influence"]
            if fields[key] not in (info["target"], info.get("alternative")):
                continue
            seen.add(trial["revision"])
            ref = {name: trial[name] for name in ("record_id", "revision")}
            if (all(recall.normalize(s) in situation for s in info.get("scope", []))
                    and not closed(view.db, view.member, ref) and progress(view, trial)["active"]):
                yield ref
