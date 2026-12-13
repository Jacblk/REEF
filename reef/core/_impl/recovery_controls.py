"""Local protocol for current recovery authority.

Records and their witness live outside a snapshot. Agreement is exact and
append-only within this process: a gap, a witness mismatch, or a sequence
behind one already observed denies every right. A jointly restored stale pair
can still agree, so this is not independent durability and it never proves
that a remote owner has stopped. Dispatch stays disabled.
"""

import json
import os
from pathlib import Path
import stat
from uuid import uuid4

from reef._foundation import canonical, digest, safe_directory
from .accounts import identifier, reply


FORMAT = "reef-recovery-control-v1"
WITNESS_FORMAT = "reef-recovery-controls-witness-v1"
MAX_RECORDS = 4096
EFFECTS = {"establish", "grant", "withdraw", "revoke", "terminate", "advance", "occupy"}
ACTIONS = {"identity", "memory", "original_operation"}
FIELDS = {"format", "sequence", "previous", "operation_id", "profile_id", "generation",
          "effect", "member_id", "action", "reference", "effect_id"}


def _private(path, *, directory=False):
    value = path.lstat()
    if (not (stat.S_ISDIR(value.st_mode) if directory else stat.S_ISREG(value.st_mode))
            or not directory and value.st_nlink != 1
            or os.name == "posix" and (value.st_uid != os.geteuid() or value.st_mode & 0o077)):
        raise PermissionError("Recovery controls must be private and unredirected")
    if path.resolve() != path:
        raise PermissionError("Redirected recovery controls")


def _sync(folder):
    if os.name == "posix":
        descriptor = os.open(folder, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _write(path, value):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(value)
        stream.flush()
        os.fsync(stream.fileno())


def _replace(path, value):
    temporary = path.parent / (".control-" + uuid4().hex)
    try:
        _write(temporary, value)
        os.replace(temporary, path)
        _sync(path.parent)
    finally:
        if temporary.exists():
            temporary.unlink()


def _read(path, limit):
    safe_directory(path.parent)
    _private(path)
    with path.open("rb") as stream:
        value = stream.read(limit + 1)
    if len(value) > limit:
        raise ValueError("Recovery control record exceeds its finite budget")
    return value


def _json(value):
    def unique(pairs):
        result = {}
        for key, item in pairs:
            if key in result:
                raise ValueError("Duplicate recovery control field")
            result[key] = item
        return result
    return json.loads(value, object_pairs_hook=unique,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Invalid number")))


def _nested(parent, child):
    return child == parent or parent in child.parents


def _reference(value):
    if value is None:
        return None
    if type(value) is not dict or not value:
        raise ValueError("Invalid recovery control reference")
    encoded = canonical(value)
    if len(encoded) > 1024 or json.loads(encoded) != value:
        raise ValueError("Invalid recovery control reference")
    return json.loads(encoded)


def _optional_id(value):
    if value is None:
        return True
    try:
        identifier(value)
    except ValueError:
        return False
    return True


def _record_ok(record, previous):
    if (type(record) is not dict or set(record) != FIELDS or record["format"] != FORMAT
            or type(record["sequence"]) is not int or type(record["generation"]) is not int
            or record["sequence"] < 1 or record["generation"] < 1 or record["effect"] not in EFFECTS
            or record["previous"] != previous or not _optional_id(record["member_id"])
            or not _optional_id(record["effect_id"]) or record["action"] not in ACTIONS | {None}):
        return False
    try:
        identifier(record["operation_id"])
        identifier(record["profile_id"])
    except ValueError:
        return False
    reference = record["reference"]
    if reference is None:
        return True
    if type(reference) is not dict or not reference:
        return False
    try:
        encoded = canonical(reference)
    except (TypeError, ValueError):
        return False
    return len(encoded) <= 1024 and json.loads(encoded) == reference


def _semantic(record):
    reference = None if record["reference"] is None else canonical(record["reference"])
    return (record["effect"], record["profile_id"], record["member_id"], record["action"],
            reference, record["effect_id"])


def _fold(records):
    generation, profile = 0, None
    revoked = terminated = False
    rights, occupations, seen = set(), {}, set()
    for record in records:
        if record["operation_id"] in seen:
            return None
        seen.add(record["operation_id"])
        if profile is None:
            profile = record["profile_id"]
        elif record["profile_id"] != profile or revoked or terminated:
            return None
        effect = record["effect"]
        if effect == "establish":
            if (generation != 0 or record["generation"] != 1 or record["member_id"] is not None
                    or record["action"] is not None or record["reference"] is not None
                    or record["effect_id"] is not None):
                return None
            generation = 1
            continue
        if generation < 1:
            return None
        if effect == "advance":
            if (record["generation"] != generation + 1 or record["member_id"] is not None
                    or record["action"] is not None or record["reference"] is not None
                    or record["effect_id"] is not None):
                return None
            generation += 1
            rights.clear()
            continue
        if record["generation"] != generation:
            return None
        if effect == "grant":
            if record["member_id"] is None or record["action"] is None or record["effect_id"] is not None:
                return None
            rights.add(_right(record))
        elif effect == "withdraw":
            if record["member_id"] is None or record["action"] is None or record["effect_id"] is not None:
                return None
            _withdraw(rights, record)
        elif effect == "revoke":
            if not _bare(record):
                return None
            revoked, rights = True, set()
        elif effect == "terminate":
            if not _bare(record):
                return None
            terminated, rights = True, set()
        elif effect == "occupy":
            if (record["member_id"] is None or record["effect_id"] is None or record["action"] is not None
                    or record["reference"] is not None or record["effect_id"] in occupations):
                return None
            occupations[record["effect_id"]] = record
        else:
            return None
    if profile is None:
        return None
    return {"sequence": len(records), "generation": generation, "profile_id": profile,
            "revoked": revoked, "terminated": terminated, "rights": rights, "occupations": occupations}


def _bare(record):
    return (record["member_id"] is None and record["action"] is None
            and record["reference"] is None and record["effect_id"] is None)


def _right(record):
    reference = "*" if record["reference"] is None else canonical(record["reference"])
    return (record["member_id"], record["action"], reference)


def _withdraw(rights, record):
    if record["reference"] is None:
        rights.difference_update({item for item in rights
                                  if item[0] == record["member_id"] and item[1] == record["action"]})
    else:
        rights.discard(_right(record))


def _empty():
    return {"sequence": 0, "generation": None, "profile_id": None, "revoked": False,
            "terminated": False, "rights": set(), "occupations": {}}


class RecoveryControls:
    """Append-only current authority consulted independently of a snapshot."""

    def __init__(self, root, witness):
        self.root = self._directory(root)
        self.witness = self._directory(witness)
        if _nested(self.root, self.witness) or _nested(self.witness, self.root):
            raise ValueError("Recovery control witness must stay outside the control record")
        self._seen = 0

    @staticmethod
    def _directory(value):
        path = Path(value).absolute()
        path.mkdir(mode=0o700, exist_ok=True)
        path = safe_directory(path)
        _private(path, directory=True)
        return path

    def establish(self, profile_id, operation_id):
        return self._commit(operation_id, "establish", profile_id)

    def grant(self, profile_id, member_id, action, operation_id, *, reference=None):
        return self._commit(operation_id, "grant", profile_id, member_id=member_id,
                            action=action, reference=reference)

    def withdraw(self, profile_id, member_id, action, operation_id, *, reference=None):
        return self._commit(operation_id, "withdraw", profile_id, member_id=member_id,
                            action=action, reference=reference)

    def revoke(self, profile_id, operation_id):
        return self._commit(operation_id, "revoke", profile_id)

    def terminate(self, profile_id, operation_id):
        return self._commit(operation_id, "terminate", profile_id)

    def advance(self, profile_id, operation_id):
        return self._commit(operation_id, "advance", profile_id)

    def occupy(self, profile_id, member_id, effect_id, operation_id):
        return self._commit(operation_id, "occupy", profile_id, member_id=member_id, effect_id=effect_id)

    def allows(self, profile_id, member_id, action, reference=None):
        try:
            identifier(profile_id)
            identifier(member_id)
            reference = _reference(reference)
        except (TypeError, ValueError):
            return False
        if action not in ACTIONS:
            return False
        state = self._state()
        if state is None or state["revoked"] or state["terminated"] or state["profile_id"] != profile_id:
            return False
        key = "*" if reference is None else canonical(reference)
        return (member_id, action, "*") in state["rights"] or (member_id, action, key) in state["rights"]

    def agrees(self, sequence):
        if type(sequence) is not int or sequence < 1:
            return False
        state = self._state()
        return state is not None and state["sequence"] == sequence

    def execution(self, profile_id, generation):
        identifier(profile_id)
        if type(generation) is not int or generation < 1:
            raise ValueError("Invalid execution generation")
        state = self._state()
        current = None if state is None else state["generation"]
        reason = "recovery_controls_invalid" if state is None else "old_owner_not_fenced"
        return reply("rejected", {"dispatch_enabled": False, "old_owner_fenced": False,
                                  "generation": current}, reason)

    def occupation(self, effect_id):
        identifier(effect_id)
        state = self._state()
        if state is None:
            return reply("rejected", reason="recovery_controls_invalid")
        found = state["occupations"].get(effect_id)
        if found is None:
            return reply("unknown", reason="effect_not_recorded")
        return reply("known", {"profile_id": found["profile_id"], "member_id": found["member_id"],
                               "operation_id": found["operation_id"], "state": "occupied"})

    def status(self):
        state = self._state()
        return {"dispatch_enabled": False, "old_owner_fenced": False, "durable": False,
                "consistent": state is not None,
                "sequence": None if state is None else state["sequence"],
                "generation": None if state is None else state["generation"],
                "profile_id": None if state is None else state["profile_id"],
                "revoked": bool(state and state["revoked"]),
                "terminated": bool(state and state["terminated"])}

    def _state(self):
        records = self._load()
        if records is None:
            return None
        return _empty() if not records else _fold(records)

    def _load(self):
        witness_path = self.witness / "acknowledgement.json"
        try:
            entries = list(self.root.iterdir())
        except OSError:
            return None
        if not entries and not witness_path.exists():
            return None if self._seen else []
        if sorted(path.name for path in entries) != ["records"] or not witness_path.is_file():
            return None
        folder = self.root / "records"
        try:
            safe_directory(folder)
            _private(folder, directory=True)
            names = sorted(path.name for path in folder.iterdir())
        except (OSError, ValueError):
            return None
        expected = [f"{index:08d}.json" for index in range(1, len(names) + 1)]
        if not names or names != expected:
            return None
        records, previous = [], None
        for name in expected:
            try:
                record = _json(_read(folder / name, 16384))
            except (OSError, ValueError):
                return None
            if not _record_ok(record, previous) or record["sequence"] != len(records) + 1:
                return None
            records.append(record)
            previous = digest(record)
        try:
            witness = _json(_read(witness_path, 4096))
        except (OSError, ValueError):
            return None
        if witness != {"format": WITNESS_FORMAT, "sequence": len(records), "record_digest": previous,
                       "profile_id": records[-1]["profile_id"], "generation": records[-1]["generation"]}:
            return None
        if _fold(records) is None or len(records) < self._seen:
            return None
        self._seen = len(records)
        return records

    def _commit(self, operation_id, effect, profile_id, *, member_id=None, action=None,
                reference=None, effect_id=None):
        identifier(operation_id)
        identifier(profile_id)
        if member_id is not None:
            identifier(member_id)
        if effect_id is not None:
            identifier(effect_id)
        if action is not None and action not in ACTIONS:
            raise ValueError("Invalid recovery control action")
        reference = _reference(reference)
        records = self._load()
        if records is None:
            return reply("rejected", reason="recovery_controls_invalid")
        proposed = (effect, profile_id, member_id, action,
                    None if reference is None else canonical(reference), effect_id)
        prior = next((item for item in records if item["operation_id"] == operation_id), None)
        if prior is not None:
            if _semantic(prior) != proposed:
                return reply("rejected", reason="operation_conflict")
            return _outcome(prior)
        if len(records) >= MAX_RECORDS:
            return reply("rejected", reason="recovery_control_capacity")
        generation, reason = _transition(records, effect, profile_id, member_id, action, reference, effect_id)
        if reason is not None:
            return reply("rejected", reason=reason)
        record = {"format": FORMAT, "sequence": len(records) + 1,
                  "previous": None if not records else digest(records[-1]),
                  "operation_id": operation_id, "profile_id": profile_id, "generation": generation,
                  "effect": effect, "member_id": member_id, "action": action, "reference": reference,
                  "effect_id": effect_id}
        folder = self.root / "records"
        folder.mkdir(mode=0o700, exist_ok=True)
        safe_directory(folder)
        _private(folder, directory=True)
        path = folder / f"{record['sequence']:08d}.json"
        encoded = (canonical(record) + "\n").encode("ascii")
        try:
            _write(path, encoded)
            _sync(folder)
            _replace(self.witness / "acknowledgement.json", (canonical({
                "format": WITNESS_FORMAT, "sequence": record["sequence"], "record_digest": digest(record),
                "profile_id": profile_id, "generation": generation}) + "\n").encode("ascii"))
        except OSError:
            return reply("rejected", reason="recovery_controls_unconfirmed")
        self._seen = record["sequence"]
        return _outcome(record)


def _transition(records, effect, profile_id, member_id, action, reference, effect_id):
    if not records:
        if effect != "establish" or member_id or action or reference or effect_id:
            return None, "recovery_controls_not_established"
        return 1, None
    state = _fold(records)
    if state is None:
        return None, "recovery_controls_invalid"
    if state["profile_id"] != profile_id or effect == "establish":
        return None, "recovery_profile_conflict"
    if state["revoked"]:
        return None, "recovery_controls_revoked"
    if state["terminated"]:
        return None, "recovery_controls_terminated"
    if effect == "advance":
        if member_id or action or reference or effect_id:
            raise ValueError("Invalid recovery control advance")
        return state["generation"] + 1, None
    if effect in {"revoke", "terminate"}:
        if member_id or action or reference or effect_id:
            raise ValueError("Invalid recovery control closure")
        return state["generation"], None
    if effect == "occupy":
        if member_id is None or effect_id is None or action is not None or reference is not None:
            raise ValueError("Invalid occupied recovery effect")
        if effect_id in state["occupations"]:
            return None, "effect_attribution_conflict"
        return state["generation"], None
    if effect in {"grant", "withdraw"}:
        if member_id is None or action is None or effect_id is not None:
            raise ValueError("Invalid recovery control right")
        return state["generation"], None
    raise ValueError("Invalid recovery control effect")


def _outcome(record):
    return reply("known", {"sequence": record["sequence"], "generation": record["generation"],
                           "effect": record["effect"], "operation_id": record["operation_id"],
                           "dispatch_enabled": False, "old_owner_fenced": False})
