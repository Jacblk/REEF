"""Read a separately bound terminal rule without opening the enrolled entry.

The rule document contains the operator-authored finite choice. The guest reads
it through the existing rules capability; no launch or supervisor argument
selects a controller branch. This module grants no publication or model rights.
"""

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
from uuid import UUID


FORMAT = "reef-independent-task-rule-v1"
MAX_BYTES = 8192
UNAVAILABLE = {"status": "unknown", "writes_paused": True}


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False,
                      separators=(",", ":")).encode("ascii")


def _digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _identities(run_id, task_id, scope):
    _require(all(type(value) is str and re.fullmatch("[0-9a-f]{32}", value)
                 for value in (run_id, task_id)) and run_id != task_id,
             "Independent rule requires distinct run and task IDs")
    _require(type(scope) is str and scope.startswith(run_id + ":")
             and str(UUID(scope[33:])) == scope[33:], "Independent rule scope differs")


def _reference(document):
    return {"generation": document["generation"], "head_sha256": document["head_sha256"],
            "rule_version": document["rule"]["rule_version"],
            "rule_sha256": document["rule"]["rule_sha256"]}


def _validate(document):
    _require(type(document) is dict and set(document) == {
        "format", "run_id", "task_id", "scope", "generation", "rule", "head_sha256",
        "status", "writes_paused", "adoption", "revision"}, "Invalid independent rule fields")
    _identities(document["run_id"], document["task_id"], document["scope"])
    _require(document["format"] == FORMAT and type(document["generation"]) is int
             and document["generation"] == 1 and document["status"] == "ready"
             and document["writes_paused"] is False and document["adoption"] is None
             and document["revision"] is None, "Invalid independent rule state")
    rule = document["rule"]
    _require(type(rule) is dict and set(rule) == {
        "rule_version", "rule_text", "task_choice", "rule_sha256"}, "Invalid independent rule payload")
    choice = rule["task_choice"]
    _require(type(choice) is str and choice in ("defer", "decline"), "Unsupported independent choice")
    _require(rule["rule_version"] == "task-controller-" + choice + "-v1"
             and rule["rule_text"] == "REEF bounded task controller fixture: " + choice
             + " a new non-binding task.", "Independent rule text and version differ")
    _require(rule["rule_sha256"] == _digest({key: value for key, value in rule.items()
                                           if key != "rule_sha256"}), "Independent rule content hash differs")
    _require(document["head_sha256"] == _digest({key: value for key, value in document.items()
                                                if key != "head_sha256"}), "Independent rule head hash differs")
    _require(len(canonical(document)) <= MAX_BYTES, "Independent rule exceeds its bound")
    return document


def build_rule(choice, *, run_id, task_id, scope):
    """Construct reviewable rule bytes; this grants no authority to execute them."""
    _require(type(choice) is str and choice in ("defer", "decline"), "Unsupported independent choice")
    rule = {"rule_version": "task-controller-" + choice + "-v1",
            "rule_text": "REEF bounded task controller fixture: " + choice + " a new non-binding task.",
            "task_choice": choice}
    rule["rule_sha256"] = _digest(rule)
    document = {"format": FORMAT, "run_id": run_id, "task_id": task_id, "scope": scope,
                "generation": 1, "rule": rule, "status": "ready", "writes_paused": False,
                "adoption": None, "revision": None}
    document["head_sha256"] = _digest(document)
    return _validate(document)


def rule_reference(document):
    """Return the existing four-field reference only after checking both hashes."""
    return _reference(_validate(document))


def validate_rule(document, binding):
    """Recompute the rule and head; never trust the document's asserted hashes."""
    _validate(document)
    _require(type(binding) is dict and set(binding) == {"run_id", "task_id", "scope", "rule_ref"},
             "Invalid independent rule binding")
    _require(type(binding["rule_ref"]) is dict and type(binding["rule_ref"].get("generation")) is int,
             "Invalid independent generation binding")
    _require(all(document[key] == binding[key] for key in ("run_id", "task_id", "scope"))
             and _reference(document) == binding["rule_ref"], "Independent rule binding changed")
    return document


def _json(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            _require(key not in result, "Duplicate independent rule field")
            result[key] = value
        return result
    _require(len(raw) <= MAX_BYTES, "Independent rule exceeds its bound")
    return json.loads(raw, object_pairs_hook=unique)


def _read(path, owner=None):
    path = Path(path).absolute()
    _require(path.resolve() == path, "Independent rule path has linked ancestors")
    before = path.lstat()
    _require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1,
             "Independent rule is not a single regular file")
    if owner is not None:
        parent = path.parent.lstat()
        _require(stat.S_ISDIR(parent.st_mode) and stat.S_IMODE(parent.st_mode) == 0o700
                 and (parent.st_uid, parent.st_gid) == owner
                 and (before.st_uid, before.st_gid) == owner
                 and stat.S_IMODE(before.st_mode) in (0o400, 0o600),
                 "Independent rule owner or permissions differ")
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(descriptor, "rb") as stream:
        current = os.fstat(stream.fileno())
        _require((before.st_dev, before.st_ino) == (current.st_dev, current.st_ino),
                 "Independent rule file changed during open")
        _require(stat.S_ISREG(current.st_mode) and current.st_nlink == 1
                 and (current.st_uid, current.st_gid, current.st_mode)
                 == (before.st_uid, before.st_gid, before.st_mode),
                 "Independent rule metadata changed during open")
        return _json(stream.read(MAX_BYTES + 1))


class FrozenTaskRule:
    """Portable read-only entry. Failure does not alter the frozen rule document."""

    def __init__(self, path, binding):
        self.path, self.binding = Path(path), json.loads(canonical(binding))

    def open(self):
        try:
            return validate_rule(_read(self.path), self.binding)
        except (ValueError, TypeError, OSError, UnicodeError, RecursionError):
            return dict(UNAVAILABLE)

    def lookup(self, operation):
        return dict(UNAVAILABLE)


class NativeTaskRule:
    """Read through a bounded worker under the named actual unprivileged IDs.

    ``owner_uid`` and ``owner_gid`` name B even in foreign-reader controls.
    Only a normal worker exit with matching observed credentials is confirmed;
    a failed process cannot serve as evidence of an operating-system denial.
    """

    def __init__(self, path, binding, uid, gid, *, owner_uid=None, owner_gid=None,
                 source_root=Path(__file__).resolve().parents[2], python=sys.executable,
                 timeout=8, record=None):
        if owner_uid is None and owner_gid is None:
            owner_uid, owner_gid = uid, gid
        _require(all(type(value) is int and value > 0 for value in (uid, gid, owner_uid, owner_gid))
                 and type(timeout) in (int, float) and 0 < timeout <= 10,
                 "Unprivileged rule identities and a finite timeout are required")
        self.path, self.binding = Path(path).absolute(), json.loads(canonical(binding))
        self.uid, self.gid, self.owner_uid, self.owner_gid = uid, gid, owner_uid, owner_gid
        self.source_root, self.python = Path(source_root).absolute(), str(python)
        self.timeout, self.record = timeout, record
        self.observations, self.last_observation = [], None

    def open(self):
        if not sys.platform.startswith("linux") or not hasattr(os, "geteuid") or os.geteuid() != 0:
            raise RuntimeError("Native rule identity switching requires Linux root")
        program = self.source_root / "experiments/task_lifecycle/task_rules.py"
        request = {"path": str(self.path), "binding": self.binding,
                   "owner_uid": self.owner_uid, "owner_gid": self.owner_gid}
        argv = [self.python, "-I", "-B", str(program), "worker"]
        observation = {"kind": "independent-rule-read", "request": request, "argv": argv,
                       "requested_uid": self.uid, "requested_gid": self.gid,
                       "started_ns": time.time_ns()}
        self.last_observation = None
        try:
            observation["worker_sha256"] = hashlib.sha256(program.read_bytes()).hexdigest()
            completed = subprocess.run(argv, input=canonical(request), capture_output=True,
                timeout=self.timeout, user=self.uid, group=self.gid, extra_groups=[],
                cwd="/", umask=0o077, env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"})
            observation.update(returncode=completed.returncode,
                stdout=completed.stdout.decode("utf-8", "replace"),
                stderr=completed.stderr.decode("utf-8", "replace"))
            _require(completed.returncode == 0 and len(completed.stderr) <= MAX_BYTES,
                     "Independent rule worker did not exit normally")
            decoded = _json(completed.stdout)
            _require(type(decoded) is dict and set(decoded) == {"identity", "reply"},
                     "Malformed independent rule worker output")
            observation.update(observed_identity=decoded["identity"], reply=decoded["reply"])
            identity = decoded["identity"]
            _require(type(identity) is dict and set(identity) == {"uid", "gid", "groups", "pid"}
                     and identity["uid"] == self.uid and identity["gid"] == self.gid
                     and identity["groups"] == [] and type(identity["pid"]) is int and identity["pid"] > 0,
                     "Independent rule worker identity differs")
            if decoded["reply"] == UNAVAILABLE:
                return dict(UNAVAILABLE)
            return validate_rule(decoded["reply"], self.binding)
        except Exception as error:
            observation["exception_type"] = type(error).__name__
            if isinstance(error, subprocess.TimeoutExpired):
                observation.update(timed_out=True,
                    stdout=(error.stdout or b"").decode("utf-8", "replace"),
                    stderr=(error.stderr or b"").decode("utf-8", "replace"))
            return dict(UNAVAILABLE)
        finally:
            observation["finished_ns"] = time.time_ns()
            self.observations.append(observation)
            self.last_observation = observation
            if self.record is not None:
                self.record(observation)

    def lookup(self, operation):
        return dict(UNAVAILABLE)


def _worker():
    identity = {"uid": os.geteuid(), "gid": os.getegid(), "groups": os.getgroups(), "pid": os.getpid()}
    try:
        request = _json(sys.stdin.buffer.read(MAX_BYTES + 1))
        _require(type(request) is dict and set(request) == {"path", "binding", "owner_uid", "owner_gid"},
                 "Invalid independent rule worker request")
        _require(type(request["path"]) is str and Path(request["path"]).is_absolute()
                 and all(type(request[key]) is int and request[key] > 0
                         for key in ("owner_uid", "owner_gid")), "Invalid independent rule worker scope")
        reply = validate_rule(_read(request["path"], (request["owner_uid"], request["owner_gid"])),
                              request["binding"])
    except (ValueError, TypeError, OSError, UnicodeError, RecursionError):
        reply = dict(UNAVAILABLE)
    sys.stdout.buffer.write(canonical({"identity": identity, "reply": reply}) + b"\n")


if __name__ == "__main__":
    if sys.argv[1:] != ["worker"]:
        raise SystemExit("Only the isolated read worker is supported")
    _worker()
