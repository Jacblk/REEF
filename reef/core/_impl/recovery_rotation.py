"""Prospective rotation authority, separate from coverage and from the repository."""

import re

from reef._foundation import digest
from .accounts import identifier
from .recovery_journal import Journal


TERMS = "reef-redundant-checkpoints-v1"
COPY = "reef-rotation-enrollment-v1"


def _valid(record):
    identifier(record["operation_id"])
    identifier(record.get("profile_id"))
    keys = {"format", "profile_id", "operation_id", "repository", "effective_after_ns"}
    if record.get("format") == COPY:
        keys.update(("rotation_id", "captured_at_ns", "published_at_ns", "bundle_digest"))
        identifier(record.get("rotation_id"))
        if (type(record.get("captured_at_ns")) is not int or type(record.get("published_at_ns")) is not int
                or type(record.get("bundle_digest")) is not str
                or not re.fullmatch("[0-9a-f]{64}", record["bundle_digest"])):
            raise ValueError("Invalid rotation enrollment")
    if (set(record) != keys or record["format"] not in (TERMS, COPY)
            or type(record["effective_after_ns"]) is not int or record["effective_after_ns"] < 0
            or type(record["repository"]) is not str or not re.fullmatch("[0-9a-f]{64}", record["repository"])):
        raise ValueError("Invalid rotation authority")


class Rotation:
    """Only a trusted adapter for the applicable rights holders can opt in."""

    def __init__(self, ledger, repository, profile, authorize):
        if authorize is not None and not callable(authorize):
            raise ValueError("A current rotation authority is required")
        self.ledger = ledger
        self.repository = digest([str(repository), str(profile)])
        self.authorize = authorize

    def permits(self, action, identity):
        try:
            return self.authorize(identity["profile_id"], action, dict(identity)) is True
        except Exception:
            return False

    def establish(self, operation_id, profile_id, now):
        journal = Journal(self.ledger, "policies", _valid)
        prior = journal.records.get(operation_id)
        if prior:
            if (prior["profile_id"] != profile_id or prior["repository"] != self.repository
                    or prior["format"] != TERMS):
                return None, "operation_conflict"
            return prior, None
        terms = {"format": TERMS, "operation_id": operation_id, "profile_id": profile_id,
                 "effective_after_ns": now, "repository": self.repository}
        if not self.permits("preauthorize_rotation", terms):
            return None, "custody_not_authorized"
        journal.append(terms)
        return terms, None

    def _enrollment(self, terms, record):
        if (not terms or terms["format"] != TERMS or terms["repository"] != self.repository
                or record["profile_id"] != terms["profile_id"]
                or record["captured_at_ns"] <= terms["effective_after_ns"]):
            return None
        return {**terms, "format": COPY, "rotation_id": terms["operation_id"],
                **{k: record[k] for k in ("operation_id", "bundle_digest", "captured_at_ns", "published_at_ns")}}

    def enroll(self, rotation_id, record):
        """Called only after a new publication passes readback, never on replay."""
        terms = Journal(self.ledger, "policies", _valid).records.get(rotation_id)
        entry = self._enrollment(terms, record)
        if entry is None or not self.permits("enroll", entry):
            return False
        Journal(self.ledger, "enrollments", _valid).append(entry)
        return True

    def enrolled(self, records, markers):
        """Every enrolled identity must match a live point or its disposal marker."""
        policies = Journal(self.ledger, "policies", _valid).records
        enrolled = Journal(self.ledger, "enrollments", _valid).records
        live = {item["operation_id"]: item for item in records}
        matches, unresolved = {}, []
        for op, entry in enrolled.items():
            if entry["format"] != COPY:
                raise ValueError("Invalid enrollment journal")
            policy = policies.get(entry["rotation_id"])
            if op in live and self._enrollment(policy, live[op]) == entry:
                matches[op] = entry
            elif op not in live and op in markers and self._enrollment(
                    policy, dict(markers[op], published_at_ns=entry["published_at_ns"])) == entry:
                continue
            else:
                unresolved.append(op)
        return matches, sorted(unresolved)
