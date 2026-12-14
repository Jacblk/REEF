"""Local protocol for current recovery authority.

Records and their witness live outside a snapshot. Agreement is exact and
append-only within this process: a gap, a witness mismatch, or a sequence
behind one already observed denies every right. A jointly restored stale pair
can still agree, so this is not independent durability and it never proves
that a remote owner has stopped. Dispatch stays disabled.
"""

import hashlib
import json
import os
from pathlib import Path
import threading

from reef._foundation import canonical, digest, safe_directory
from .accounts import identifier, reply
from .control_storage import headroom
from .ownership import ExecutionOwnership
from .recovery_io import _append, _json, _private, _read, _replace, _sync, _write


FORMAT = "reef-recovery-control-v1"
WITNESS_FORMAT = "reef-recovery-controls-witness-v1"
SEGMENT_ROWS = 256
RECORD_BYTES = 16384
RESERVE = ".closure-reserve"
RESERVE_BYTES = 4 * RECORD_BYTES
RESTRICTIONS = {"withdraw", "revoke", "terminate"}
EFFECTS = {"establish", "grant", "withdraw", "revoke", "terminate", "advance", "occupy"}
ACTIONS = {"identity", "memory", "original_operation"}
FIELDS = {"format", "sequence", "previous", "operation_id", "profile_id", "generation",
          "effect", "member_id", "action", "reference", "effect_id"}


def _reserve(directories, *, restrictive):
    """Keep allocated blocks on both filesystems ahead of ordinary admission."""
    low = any(headroom(folder, reserve=RESERVE_BYTES)["admission_closed"] for folder in directories)
    if low and not restrictive:
        return False
    for folder in directories:
        path = folder / RESERVE
        if path.exists() or path.is_symlink():
            _private(path)
            if restrictive and low:
                path.unlink()
                _sync(folder)
            elif not restrictive and path.stat().st_size != RESERVE_BYTES:
                _replace(path, os.urandom(RESERVE_BYTES))
        elif not restrictive:
            _write(path, os.urandom(RESERVE_BYTES))
            _sync(folder)
    return True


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


def _intent(record):
    return digest([record[k] for k in (
        "effect", "profile_id", "member_id", "action", "reference", "effect_id")])


class _Chain:
    """A rebuildable replay index. Check the actual segments before every use."""

    def __init__(self):
        self.files = {}
        self.prior = {}
        self.last = None
        self.tail = None
        self.state = _empty()

    def accept(self, record):
        state = self.state
        if (not _record_ok(record, self.last) or record["sequence"] != state["sequence"] + 1
                or record["operation_id"] in self.prior):
            raise ValueError("Invalid recovery control chain")
        operation, effect = record["operation_id"], record["effect"]
        generation, reason = _transition(state, effect, record["profile_id"], record["member_id"],
                                         record["action"], record["reference"], record["effect_id"])
        if reason or generation != record["generation"]:
            raise ValueError("Invalid recovery control transition")
        self.prior[operation] = (_intent(record), record["sequence"], generation)
        self.last = digest(record)
        state.update(generation=generation, profile_id=record["profile_id"], sequence=record["sequence"])
        if effect in {"advance", "revoke", "terminate"}:
            state["rights"].clear()
            state.update(revoked=effect == "revoke", terminated=effect == "terminate")
        elif effect == "grant":
            state["withdrawn"].discard(_right(record))
            state["rights"].add(_right(record))
        elif effect == "withdraw":
            _withdraw(state["rights"], record)
            if record["reference"] is not None:
                state["withdrawn"].add(_right(record))
        elif effect == "occupy":
            state["occupations"][record["effect_id"]] = record

    def witness(self):
        return {"format": WITNESS_FORMAT, "record_digest": self.last,
                **{key: self.state[key] for key in ("sequence", "profile_id", "generation")}}

    def verify(self, folder, witness, seen, tip):
        # A v1 file is one immutable event. New segments start at the next
        # sequence and append whole lines. No rewrite of the old chain is needed.
        names = sorted((p.name for p in folder.iterdir()), key=lambda n: int(n.split(".")[0]))
        if not names or names[:len(self.files)] != list(self.files):
            raise ValueError("Missing recovery control segment")
        for name in names:
            path = folder / name
            legacy = name.endswith(".json")
            data = _read(path, RECORD_BYTES if legacy else RECORD_BYTES * SEGMENT_ROWS)
            checksum = hashlib.sha256(data).digest()
            if name in self.files:
                if checksum != self.files[name]:
                    raise ValueError("Changed recovery control segment")
                continue
            start = self.state["sequence"] + 1
            if name != f"{start:08d}." + ("json" if legacy else "jsonl"):
                raise ValueError("Gap in recovery control segments")
            lines = [data] if legacy else data.splitlines()
            if not 0 < len(lines) <= SEGMENT_ROWS or not legacy and not data.endswith(b"\n"):
                raise ValueError("Invalid recovery control segment")
            for line in lines:
                if len(line) > RECORD_BYTES:
                    raise ValueError("Invalid recovery control record")
                self.accept(_json(line))
                if self.state["sequence"] == seen and self.last != tip:
                    raise ValueError("Forked recovery control history")
            self.files[name] = checksum
            self.tail = (path, data) if not legacy and len(lines) < SEGMENT_ROWS else None
        if canonical(witness) != canonical(self.witness()):
            raise ValueError("Unconfirmed recovery controls")

    def append(self, folder, record):
        line = (canonical(record) + "\n").encode("ascii")
        if self.tail is None:
            path, data = folder / f"{record['sequence']:08d}.jsonl", b""
            _write(path, line)
            _sync(folder)
        else:
            path, data = self.tail
            _append(path, line)
        self.accept(record)
        data += line
        self.files[path.name] = hashlib.sha256(data).digest()
        self.tail = (path, data) if data.count(b"\n") < SEGMENT_ROWS else None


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
            "terminated": False, "rights": set(), "withdrawn": set(), "occupations": {}}


class RecoveryControls:
    """Append-only current authority consulted independently of a snapshot."""

    def __init__(self, root, witness):
        self.root = self._directory(root)
        self.witness = self._directory(witness)
        if _nested(self.root, self.witness) or _nested(self.witness, self.root):
            raise ValueError("Recovery control witness must stay outside the control record")
        self._seen = 0
        self._tip = None
        self._unconfirmed = False
        self._chain = None
        self._mutex = threading.RLock()
        self._writer = ExecutionOwnership(self.witness)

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

    def allows(self, profile_id, member_id, action, reference=None, *, acknowledged=None):
        try:
            identifier(profile_id)
            identifier(member_id)
            reference = _reference(reference)
        except (TypeError, ValueError):
            return False
        if action not in ACTIONS:
            return False
        with self._mutex:
            state = self._state()
            if state is None or state["revoked"] or state["terminated"] or state["profile_id"] != profile_id:
                return False
            if acknowledged is not None and (type(acknowledged) is not int or state["sequence"] != acknowledged):
                return False
            key = "*" if reference is None else canonical(reference)
            if (member_id, action, key) in state["withdrawn"]:
                return False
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
        with self._mutex:
            chain = self._load()
            return None if chain is None else dict(chain.state)

    def _load(self):
        witness = self.witness / "acknowledgement.json"
        folder = self.root / "records"
        try:
            if self._unconfirmed or any(p.name.startswith("pending-") for p in self.witness.iterdir()):
                return None
            entries = {p.name for p in self.root.iterdir()}
            entries.discard(RESERVE)
            if not entries and not witness.exists() and not witness.is_symlink() and not self._seen:
                return _Chain()
            if entries != {"records"}:
                return None
            safe_directory(folder)
            _private(folder, directory=True)
            ack = _json(_read(witness, 4096))
            chain = self._chain or _Chain()
            if self._chain is not None:
                try:
                    chain.verify(folder, ack, self._seen, self._tip)
                except ValueError:
                    # Another writer may have extended the last open segment.
                    chain = _Chain()
                    chain.verify(folder, ack, self._seen, self._tip)
            else:
                chain.verify(folder, ack, self._seen, self._tip)
            if (chain.state["sequence"] < self._seen or ack != _json(_read(witness, 4096))
                    or any(p.name.startswith("pending-") for p in self.witness.iterdir())
                    or any(p.name.startswith("pending-") for p in self.root.iterdir())):
                return None
            self._chain = chain
            self._seen, self._tip = chain.state["sequence"], chain.last
            return chain
        except (OSError, TypeError, ValueError, RecursionError):
            self._chain = None
            return None

    def _suspend(self, operation_id):
        """Persist a denial if a restrictive request cannot reach the journal."""
        self._unconfirmed = True
        name = "pending-denial-" + operation_id
        for directory in (self.witness, self.root):
            try:
                _write(directory / name, operation_id.encode("ascii"))
                _sync(directory)
                return
            except OSError:
                continue
        # Removing the acknowledgement may still work without a free inode.
        try:
            (self.witness / "acknowledgement.json").unlink()
            _sync(self.witness)
        except OSError:
            pass

    def _commit(self, operation_id, effect, profile_id, **kwargs):
        identifier(operation_id)
        identifier(profile_id)
        with self._mutex:
            acquired = False
            try:
                with self._writer.hold(owner=True):
                    acquired = True
                    return self._record(operation_id, effect, profile_id, **kwargs)
            except OSError:
                self._chain = None
                if not acquired and effect in RESTRICTIONS:
                    # A competing writer may still be finalizing a grant.
                    # Its completion cannot remove this independent denial.
                    self._suspend(operation_id)
                return reply("unknown", reason="recovery_controls_unconfirmed")

    def _record(self, operation_id, effect, profile_id, *, member_id=None, action=None,
                reference=None, effect_id=None):
        if member_id is not None:
            identifier(member_id)
        if effect_id is not None:
            identifier(effect_id)
        if action is not None and action not in ACTIONS:
            raise ValueError("Invalid recovery control action")
        reference = _reference(reference)
        chain = self._load()
        if chain is None:
            return reply("rejected", reason="recovery_controls_invalid")
        state = chain.state
        record = {"format": FORMAT, "sequence": state["sequence"] + 1, "previous": chain.last,
                  "operation_id": operation_id, "profile_id": profile_id, "effect": effect,
                  "member_id": member_id, "action": action, "reference": reference, "effect_id": effect_id}
        prior = chain.prior.get(operation_id)
        if prior:
            if prior[0] != _intent(record):
                return reply("rejected", reason="operation_conflict")
            return _outcome(dict(record, sequence=prior[1], generation=prior[2]))
        generation, reason = _transition(state, effect, profile_id, member_id, action, reference, effect_id)
        if reason is not None:
            return reply("rejected", reason=reason)
        witness = self.witness / "acknowledgement.json"
        pending = self.witness / ("pending-" + operation_id)
        if effect in RESTRICTIONS:
            # A full device can require blocks just to rename the witness.
            # Invalidate it before appending. An interrupted change must deny
            # the old grants even after the next open.
            try:
                _reserve((self.root, self.witness), restrictive=True)
                witness.rename(pending)
                _sync(self.witness)
            except OSError:
                self._suspend(operation_id)
                raise
        elif not _reserve((self.root, self.witness), restrictive=False):
            return reply("rejected", reason="recovery_control_capacity")
        record["generation"] = generation
        folder = self.root / "records"
        folder.mkdir(mode=0o700, exist_ok=True)
        safe_directory(folder)
        _private(folder, directory=True)
        chain.append(folder, record)
        _sync(self.root)
        _replace(witness, (canonical(chain.witness()) + "\n").encode("ascii"))
        if effect in RESTRICTIONS:
            pending.unlink()
            _sync(self.witness)
        self._seen, self._tip = record["sequence"], chain.last
        self._chain = chain
        return _outcome(record)


def _transition(state, effect, profile_id, member_id, action, reference, effect_id):
    if not state["sequence"]:
        if effect != "establish" or member_id or action or reference or effect_id:
            return None, "recovery_controls_not_established"
        return 1, None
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
