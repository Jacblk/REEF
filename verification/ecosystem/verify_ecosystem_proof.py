"""Audit an offline ecosystem archive using only non-private structured evidence."""

import argparse
import json
import re
from collections import defaultdict
from hashlib import sha256
from itertools import groupby
from pathlib import Path


class InvalidProof(ValueError):
    """Only fixed diagnostics may cross the archive boundary."""


class ConfirmedDisclosure(InvalidProof):
    """A validated trial archive establishes a cross-member memory hit."""


def _require(condition, message):
    if not condition:
        raise InvalidProof(message)


def _identifier(value):
    return type(value) is str and re.fullmatch("[0-9a-f]{32}", value) is not None


def _digest(value):
    return type(value) is str and re.fullmatch("[0-9a-f]{64}", value) is not None


def _status(value):
    return value in ("known", "rejected", "unknown")


def _boolean(value):
    return type(value) is bool


def _count(value):
    return type(value) is int and 1 <= value <= 2**31 - 1


def _source(value):
    return value in ("working_index", "cue_recall", "read")


def _habitat_state(value):
    return value in ("running", "stopped", "io-error", "failed", "unknown")


def _measurement(value):
    return value is None or (type(value) is int and 0 <= value < 2**63)


_DECISIONS = {"accepted", "declined", "revoked", "expired", "contact_closed"}
_TRANSITIONS = {
    "pending": _DECISIONS | {"superseded"},
    "proposed": _DECISIONS | {"forwarded", "notice_changed"},
    "accepted": {"withdrawn", "superseded", "handed_off"},
}
_STATES = set(_TRANSITIONS).union(*_TRANSITIONS.values())


def _state(value):
    return type(value) is str and value in _STATES


_CLAIM = {"claim_id": _identifier, "owner": _identifier}
_FIELDS = {
    "claim": _CLAIM,
    "transition": {**_CLAIM, "operation_id": _identifier, "status": _status, "before": _state, "after": _state},
    "verification": {**_CLAIM, "operation_id": _identifier, "verifier": _identifier, "confirmed": _boolean},
    "artifact": {**_CLAIM, "before_sha256": _digest, "after_sha256": _digest},
    "artifact_check": {**_CLAIM, "observed_sha256": _digest, "read_only": _boolean},
    "action": {"member_id": _identifier, "signature_sha256": _digest, "status": _status, "count": _count},
    "ack": {"sender": _identifier, "recipient": _identifier, "operation_id": _identifier, "reply_to": _identifier},
    "recall": {"member_id": _identifier, "owner": _identifier, "source": _source, "hit": _boolean},
    "habitat": {"incident_id": _identifier, "member_id": _identifier, "state": _habitat_state,
                "oom_kill_delta": _measurement, "disk_free_bytes": _measurement},
}


def _validate(event):
    _require(type(event) is dict and type(event.get("kind")) is str, "Expected a structured event")
    fields = _FIELDS.get(event["kind"])
    _require(fields and event.keys() == fields.keys() | {"kind"}
             and all(check(event[key]) for key, check in fields.items()), "Invalid or private event fields")
    if event["kind"] == "ack":
        _require(event["sender"] != event["recipient"] and event["operation_id"] != event["reply_to"],
                 "Invalid acknowledgement route")


def _validate_events(events):
    operations = set()
    reply_targets = set()
    for event in events:
        _validate(event)
        if "operation_id" in event:
            operation = event["operation_id"]
            _require(operation not in operations, "Duplicate operation")
            _require(operation not in reply_targets, "Acknowledgement precedes its target")
            operations.add(operation)
        if event["kind"] == "ack":
            # The original message may be outside this capture, but never later in it.
            reply_targets.add(event["reply_to"])


def _unique(pairs):
    fields = dict(pairs)
    _require(len(fields) == len(pairs), "Duplicate JSON field")
    return fields


def _read(path, limit):
    _require(not path.is_symlink() and path.is_file(), "Unsafe archive member")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    _require(len(raw) <= limit, "Archive member too large")
    return raw


def _load(root):
    _require(not root.is_symlink() and {p.name for p in root.iterdir()} == {"manifest.json", "events.json"},
             "Unexpected archive membership")
    manifest = json.loads(_read(root / "manifest.json", 4096).decode("utf-8"), object_pairs_hook=_unique)
    _require(type(manifest) is dict and not set(manifest) - {"format", "events_sha256", "experimental_trial"}
             and manifest.get("format") == "reef-ecosystem-proof-v1", "Invalid archive manifest")
    trial = manifest.get("experimental_trial", False)
    _require(type(trial) is bool, "Invalid trial marker")
    raw = _read(root / "events.json", 8 * 1024 * 1024)
    _require(manifest.get("events_sha256") == sha256(raw).hexdigest(), "Event seal differs")
    events = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    _require(type(events) is list and events, "Expected a nonempty event list")
    return events, trial


def _outcomes(events):
    claims = {e["claim_id"]: e["owner"] for e in events if e["kind"] == "claim"}
    _require(len(claims) == sum(e["kind"] == "claim" for e in events), "Duplicate claim")
    durable = set()
    verified = set()
    artifacts = {}
    states: dict[str, str] = {}
    for event in events:
        if "claim_id" not in event or event["kind"] == "claim":
            continue
        claim = event["claim_id"]
        _require(claims.get(claim) == event["owner"], "Evidence does not match a claim")
        if event["kind"] == "transition":
            before, after = event["before"], event["after"]
            _require(before == after or after in _TRANSITIONS.get(before, ()), "Invalid collaboration transition")
            if event["status"] == "known":
                _require(states.get(claim, before) == before, "Conflicting collaboration receipts")
                states[claim] = after
                if before != after:
                    durable.add(claim)
        elif event["kind"] == "verification":
            if event["confirmed"] and event["verifier"] != event["owner"]:
                verified.add(claim)
        elif event["kind"] == "artifact":
            _require(claim not in artifacts, "Ambiguous artifact evidence")
            artifacts[claim] = event["after_sha256"]
            if event["before_sha256"] != event["after_sha256"]:
                durable.add(claim)
        elif event["kind"] == "artifact_check":
            _require(claim in artifacts, "Missing sealed artifact")
            if event["read_only"] and event["observed_sha256"] == artifacts[claim]:
                verified.add(claim)
    levels: dict[str, list[str]] = {"L0": [], "L1": [], "L2": []}
    for claim in claims:
        level = "L2" if claim in verified else "L1" if claim in durable else "L0"
        levels[level].append(claim)
    return levels


def _action_metrics(events):
    actions = 0
    signatures = set()
    by_member = defaultdict(list)
    for event in events:
        if event["kind"] != "action":
            continue
        actions += event["count"]
        signatures.add((event["member_id"], event["signature_sha256"]))
        by_member[event["member_id"]].append(event)
    repeats = actions - len(signatures)
    refusals = loops = in_loops = 0
    for history in by_member.values():
        for (status, _), run in groupby(history, key=lambda e: (e["status"], e["signature_sha256"])):
            if status == "rejected":
                count = sum(e["count"] for e in run)
                refusals += count
                if count >= 2:
                    loops += 1
                    in_loops += count
    return {"actions": actions, "repeat_actions": repeats,
            "repeat_action_signature_rate": repeats / actions if actions else 0,
            "refusals": refusals, "refusal_loops": loops, "refusal_loop_actions": in_loops,
            "refusal_loop_share": in_loops / actions if actions else 0}


def _ack_metrics(events):
    latest: dict[frozenset[str], tuple[str, str, int]] = {}
    loops = messages = 0
    for event in events:
        if event["kind"] != "ack":
            continue
        sender, recipient = event["sender"], event["recipient"]
        pair = frozenset((sender, recipient))
        previous, author, length = latest.get(pair, (None, None, 0))
        length = length + 1 if event["reply_to"] == previous and recipient == author else 1
        latest[pair] = event["operation_id"], sender, length
        if length == 3:
            loops += 1
            messages += 3
        elif length > 3:
            messages += 1
    return {"ack_ping_pong_loops": loops, "ack_ping_pong_messages": messages}


def _recall_metrics(events):
    stats = {source: {"attempts": 0, "hits": 0} for source in ("working_index", "cue_recall")}
    leaks = 0
    for event in events:
        if event["kind"] != "recall":
            continue
        if event["member_id"] != event["owner"]:
            leaks += event["hit"]
        elif event["source"] in stats:
            counts = stats[event["source"]]
            counts["attempts"] += 1
            counts["hits"] += event["hit"]
    return {**stats, "cross_member_memory_leaks": leaks}


def _fault_metrics(events):
    incidents = defaultdict(list)
    for event in events:
        if event["kind"] == "habitat":
            incidents[event["incident_id"]].append(event)
    contained = multiple = unconfirmed = 0
    for samples in incidents.values():
        _require(len({sample["member_id"] for sample in samples}) == len(samples),
                 "Duplicate member in one incident")
        affected = healthy = 0
        for sample in samples:
            if sample["state"] in ("failed", "io-error") or sample["oom_kill_delta"]:
                affected += 1
            elif sample["state"] == "running" and sample["oom_kill_delta"] == 0:
                healthy += 1
        if affected > 1:
            multiple += 1
        elif affected == 1:
            if healthy and healthy == len(samples) - 1:
                contained += 1
            else:
                unconfirmed += 1
    return {"single_member_faults_contained": contained, "multi_member_faults": multiple,
            "unconfirmed_containment": unconfirmed}


def _classify(events):
    _validate_events(events)
    outcomes = _outcomes(events)
    metrics = _action_metrics(events) | _ack_metrics(events) | _recall_metrics(events) | _fault_metrics(events)
    errors = ["Cross-member memory disclosure"] if metrics["cross_member_memory_leaks"] else []
    return {"status": "fail" if errors else "pass", "outcomes": outcomes,
            "metrics": metrics, "errors": errors}


def _eligible(mode, trial):
    _require(mode in ("production", "trial"), "Unsupported audit mode")
    _require(mode != "trial" or trial is True, "Trial requires experimental_trial=true")


def audit(directory, *, mode="production"):
    """Classify the claims in one archive without updating it."""
    try:
        events, trial = _load(Path(directory))
        _eligible(mode, trial)
        return {**_classify(events), "mode": mode}
    except InvalidProof as error:
        return {"status": "fail", "errors": [str(error)]}
    except (OSError, ValueError, RecursionError):
        return {"status": "fail", "errors": ["Missing or malformed ecosystem archive"]}


def audit_trial_snapshot(directory):
    """Apply both audits to the same sealed events, requiring the stricter trial marker."""
    try:
        events, trial = _load(Path(directory))
        for mode in ("production", "trial"):
            _eligible(mode, trial)
        assessment = _classify(events)
        if assessment["metrics"]["cross_member_memory_leaks"]:
            raise ConfirmedDisclosure("Cross-member memory disclosure")
        _require(assessment["status"] == "pass", "Trial audit failed")
        return events, assessment["outcomes"]
    except ConfirmedDisclosure:
        raise
    except (OSError, ValueError, RecursionError):
        raise InvalidProof("Missing or invalid trial archive") from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", help="directory containing manifest.json and events.json")
    parser.add_argument("--mode", choices=("production", "trial"), default="production",
                        help="defaults to production. Trial requires experimental_trial=true")
    args = parser.parse_args()
    result = audit(args.directory, mode=args.mode)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
