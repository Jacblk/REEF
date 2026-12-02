"""Bounded Linux process acceptance; no Habitat launch or enrolled publication.

Session guest_boot values here are host-process session nonces, not KVM boots.
The trusted bootstrap supplies identity/source bindings and a fresh evidence path.
"""

import argparse
from contextlib import contextmanager
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import traceback
from uuid import UUID, uuid4
import zipfile
from hashlib import sha256


SOURCE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SOURCE))
from reef.capabilities import Context, Session
from experiments.task_lifecycle.rules import RulesAdapter
from experiments.task_lifecycle.wakeup import WakeupAdapter
from experiments.legacy.g4_cognition.trial_windows import WindowStore

MODULES = ("persistent_store.py", "return_store.py", "followup_store.py",
           "index_store.py", "resume_store.py", "review_store.py")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate_binding(binding, out):
    fields = {"principal", "b_uid", "b_gid", "a_uid", "a_gid", "core_uid", "core_gid",
              "reef_boot", "run", "registry", "output_directory", "expected_enrolled_head_sha256",
              "expected_enrolled_generation", "expected_revision_operation", "entry_hashes"}
    require(type(binding) is dict and set(binding) == fields, "Unexpected binding fields")
    require(binding["principal"] == "B", "Only enrolled B is in scope")
    require(all(type(binding[key]) is int and binding[key] > 0 for key in fields if key.endswith(("_uid", "_gid"))),
            "Expected actual unprivileged identities")
    require(len({binding[key] for key in ("b_uid", "a_uid", "core_uid")}) == 3, "Role UIDs must differ")
    require(type(binding["expected_enrolled_generation"]) is int and binding["expected_enrolled_generation"] == 7,
            "Expected the already enrolled generation 7")
    require(type(binding["reef_boot"]) is str and str(UUID(binding["reef_boot"])) == binding["reef_boot"],
            "Noncanonical outer boot")
    for key, width in (("run", 32), ("expected_revision_operation", 32), ("expected_enrolled_head_sha256", 64)):
        require(type(binding[key]) is str and re.fullmatch("[0-9a-f]{" + str(width) + "}", binding[key]),
                "Malformed identity or digest binding")
    hashes = binding["entry_hashes"]
    require(type(hashes) is dict and set(hashes) == set(MODULES)
            and all(type(digest) is str and re.fullmatch("[0-9a-f]{64}", digest) for digest in hashes.values()),
            "Bind all six installed entry modules")
    require(str(out) == binding.get("output_directory"), "Output differs from its trusted binding")
    require(all(type(binding[key]) is str for key in ("registry", "output_directory")), "Paths must be strings")
    paths = [Path(binding[key]) for key in ("registry", "output_directory")]
    require(all(path.is_absolute() and path.resolve() == path and path.parent != path for path in paths),
            "Expected canonical absolute paths without symlink ancestors")
    registry, output = paths
    require(not output.is_relative_to(registry) and not registry.is_relative_to(output),
            "Evidence must be separate from enrolled state")
    require(not os.path.lexists(output), "Output must not already exist")
    return binding


def digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def inventory(root):
    result = {}
    for path in [root, *sorted(root.rglob("*"))]:
        info = path.lstat()
        require(stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode), "Unexpected enrolled object type")
        row = {"mode": stat.S_IMODE(info.st_mode), "uid": info.st_uid, "gid": info.st_gid,
               "kind": "directory" if path.is_dir() else "file", "inode": info.st_ino}
        if path.is_file():
            row.update(size=info.st_size, sha256=digest(path))
        result[path.relative_to(root).as_posix()] = row
    return result


def confirmed_private_denial(observation, uid, gid):
    """Require a completed native-entry observation, not a sanitized transport error."""
    if not isinstance(observation, dict):
        return False
    identity = observation.get("observed_identity")
    reply = observation.get("reply")
    return (type(observation.get("returncode")) is int and observation["returncode"] == 0
            and "exception_type" not in observation and not observation.get("timed_out")
            and observation.get("requested_uid") == uid and observation.get("requested_gid") == gid
            and isinstance(identity, dict) and identity.get("uid") == uid and identity.get("gid") == gid
            and identity.get("groups") == []
            and isinstance(reply, dict) and reply == {"status": "unknown", "writes_paused": True}
            and reply["writes_paused"] is True)


class ReadEntry:
    def __init__(self, runner, program, uid, gid, role=None):
        self.runner, self.program, self.uid, self.gid, self.role = runner, program, uid, gid, role
        self.last_observation = None

    def worker(self, request):
        self.last_observation = None
        script = ("import json,os,runpy,sys\n"
                  "print('REEF_ID '+json.dumps({'uid':os.geteuid(),'gid':os.getegid(),"
                  "'groups':os.getgroups(),'pid':os.getpid()}),flush=True)\n"
                  "program=sys.argv[1];sys.argv=sys.argv[1:];runpy.run_path(program,run_name='__main__')\n")
        argv = ["/usr/bin/python3", "-I", "-B", "-c", script, str(self.program), "private"]
        if self.role is not None:
            argv.append(str(self.role))
        record = {"request": request, "argv": argv, "requested_uid": self.uid, "requested_gid": self.gid,
                  "started_ns": time.time_ns(), "started_monotonic_ns": time.monotonic_ns()}
        try:
            done = subprocess.run(argv, input=json.dumps(request).encode("ascii"), capture_output=True,
                                  timeout=8, user=self.uid, group=self.gid, extra_groups=[], cwd="/", umask=0o077,
                                  env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"})
            record.update(returncode=done.returncode, stdout=done.stdout.decode("utf-8", "replace"),
                          stderr=done.stderr.decode("utf-8", "replace"))
            lines = done.stdout.splitlines()
            require(done.returncode == 0 and len(lines) == 2 and lines[0].startswith(b"REEF_ID "),
                    "Private identity-entry worker failed")
            identity = json.loads(lines[0][8:])
            record["observed_identity"] = identity
            require(identity["uid"] == self.uid and identity["gid"] == self.gid and identity["groups"] == [],
                    "Private worker identity differs")
            reply = json.loads(lines[1])
            record["reply"] = reply
            return reply
        except Exception as error:
            record["exception_type"] = type(error).__name__
            if isinstance(error, subprocess.TimeoutExpired):
                record.update(timed_out=True, stdout=(error.stdout or b"").decode("utf-8", "replace"),
                              stderr=(error.stderr or b"").decode("utf-8", "replace"))
            raise
        finally:
            record["finished_ns"] = time.time_ns()
            self.last_observation = record
            self.runner.record("worker", record)

    def open(self):
        return self.worker({"op": "open"})

    def lookup(self, operation):
        return self.worker({"op": "query", "operation": operation})


class WritableEntry(ReadEntry):
    lose_reply = False

    def authorize(self, request):
        return self.worker(request)

    def publish(self, request):
        require(self.role in self.runner.scratch_roles, "Only fresh scratch permits publication")
        receipt = self.runner.store.publish(self.role, self.uid, self.gid, request)
        self.runner.record("publisher", {"request": request, "receipt": receipt, "euid": os.geteuid(),
                                         "head_file_sha256": digest(self.role / "head.json")})
        if self.lose_reply:
            raise ConnectionError("Injected loss after scratch publication")
        return {"receipt": receipt, "head": digest(self.role / "head.json")}


class Acceptance:
    def __init__(self, binding, out):
        self.binding, self.out = binding, out
        self.registry, self.enrolled = Path(binding["registry"]), Path(binding["registry"]) / "B"
        self.scope = binding["run"] + ":" + binding["reef_boot"]
        self.sequence, self.checks, self.scratch_roles = 0, [], set()
        self.before = None

    def write(self, name, value):
        with (self.out / name).open("x", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=True, indent=2)
            stream.write("\n")

    def record(self, kind, value):
        self.sequence += 1
        self.write(f"events/{self.sequence:04d}-{kind}.json", value)
        return value

    def check(self, name, condition):
        self.checks.append({"name": name, "pass": bool(condition)})
        require(condition, "Acceptance check failed: " + name)

    def session(self, api, writable=False):
        context = Context("B", self.scope, str(uuid4()))
        self.record("session-binding", {"context": vars(context), "guest_boot_meaning": "host-process session nonce"})
        return Session(context, [RulesAdapter(context, api)],
                       authorize=lambda ctx, cap, action, args, operation: cap == "rules" and
                       action in (("read", "lookup", "revise") if writable else ("read", "lookup")))

    def read(self, session, version=None):
        args = {} if version is None else {"version": version}
        return self.record("read", session.execute("rules", {"version": 1, "action": "read", "arguments": args}))

    def revise(self, current):
        request = self.fixture.request_fixture({"head_sha256": current["head_sha256"], "rule": current["rule"]})
        return {"version": 1, "action": "revise", "operation_id": uuid4().hex,
                "arguments": {k: v for k, v in request.items() if k not in ("op", "operation", "guest_boot")}}

    def load_fixture(self):
        legacy = SOURCE / "experiments" / "legacy" / "g4_cognition"
        sys.path.insert(0, str(legacy))
        try:
            spec = importlib.util.spec_from_file_location("native_revision_fixture", SOURCE / "tests/experiments/legacy/g4_cognition/test_revision_store.py")
            self.fixture = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.fixture)
        finally:
            sys.path.pop(0)
        self.fixture.UID, self.fixture.GID = self.binding["b_uid"], self.binding["b_gid"]
        self.store = self.fixture.store

    @contextmanager
    def scratch(self, name):
        with tempfile.TemporaryDirectory(prefix="reef-cap-native-", dir="/var/tmp") as temporary:
            root = Path(temporary).resolve()
            require(root.parent == Path("/var/tmp"), "Unexpected scratch location")
            root.chmod(0o711)
            role, entry = root / "B", root / "entry"
            try:
                self.fixture.create_entry(role, native=True)
                self.scratch_roles.add(role)
                entry.mkdir(mode=0o755)
                entry.chmod(0o755)
                for name_ in MODULES:
                    shutil.copyfile(SOURCE / "experiments" / "legacy" / "g4_cognition" / name_, entry / name_)
                    (entry / name_).chmod(0o444)
                    require(digest(entry / name_) == self.binding["entry_hashes"][name_], "Scratch source differs")
                yield WritableEntry(self, entry / "persistent_store.py", self.binding["b_uid"],
                                    self.binding["b_gid"], role)
            finally:
                self.write(f"scratch-{name}-inventory.json", inventory(root))
                with zipfile.ZipFile(self.out / f"scratch-{name}.zip", "x", zipfile.ZIP_DEFLATED) as archive:
                    for path in sorted(root.rglob("*")):
                        if path.is_file():
                            archive.write(path, path.relative_to(root).as_posix())
                self.scratch_roles.discard(role)

    def denied_paths(self, api, label):
        script = ("import json,os,sys\nrows=[]\n"
                  "for path in sys.argv[1:]:\n"
                  " for flag,label in ((os.O_RDONLY,'read'),(os.O_WRONLY,'write')):\n"
                  "  try: fd=os.open(path,flag);os.close(fd);allowed=True;error=None\n"
                  "  except OSError as exc: allowed=False;error=exc.errno\n"
                  "  rows.append({'path':path,'action':label,'allowed':allowed,'errno':error})\n"
                  "print(json.dumps({'uid':os.geteuid(),'gid':os.getegid(),'groups':os.getgroups(),'results':rows}))\n")
        paths = [api.role / name for name in ("head.json", "private/checkpoint.sqlite", "return/rule-offer.json")]
        done = subprocess.run(["/usr/bin/python3", "-I", "-B", "-c", script, *map(str, paths)],
                              user=api.uid, group=api.gid, extra_groups=[], cwd="/", capture_output=True,
                              timeout=8, env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"})
        self.record("permissions", {"role": label, "returncode": done.returncode,
                                     "stdout": done.stdout.decode(), "stderr": done.stderr.decode()})
        require(done.returncode == 0, "Foreign permission probe failed")
        observed = json.loads(done.stdout)
        self.check(label + "_cannot_open_private_files", observed["uid"] == api.uid and observed["gid"] == api.gid
                   and observed["groups"] == [] and len(observed["results"]) == 6
                   and all(row["allowed"] is False and row["errno"] in (1, 13) for row in observed["results"]))

    def normal(self):
        with self.scratch("normal") as api:
            session = self.session(api, True)
            original = self.read(session)
            self.check("scratch_initial_generation_6", original["status"] == "known" and original["result"]["generation"] == 6)
            command = self.revise(original["result"])
            before = inventory(api.role)
            for label in ("a", "core"):
                foreign = WritableEntry(self, api.program, self.binding[label + "_uid"], self.binding[label + "_gid"], api.role)
                denied = self.session(foreign, True)
                read = self.read(denied)
                self.check(label + "_identity_cannot_read", read["status"] == "unknown" and
                           confirmed_private_denial(foreign.last_observation, foreign.uid, foreign.gid))
                revised = self.record("foreign-revise", denied.execute("rules", command))
                self.check(label + "_identity_cannot_publish", revised["status"] == "unknown" and
                           confirmed_private_denial(foreign.last_observation, foreign.uid, foreign.gid))
                self.denied_paths(foreign, label)
                self.check(label + "_denial_preserves_scratch", inventory(api.role) == before)
            rejected = self.session(api).execute("rules", command)
            self.record("policy-rejection", rejected)
            self.check("current_policy_denies_revision", rejected["status"] == "rejected" and inventory(api.role) == before)
            saved = self.record("revision", session.execute("rules", command))
            self.check("scratch_revision_published", saved["status"] == "known" and saved["result"]["receipt"]["generation"] == 7)
            head = digest(api.role / "head.json")
            replay = self.record("revision-retry", session.execute("rules", command))
            self.check("exact_retry_preserves_head", replay == saved and digest(api.role / "head.json") == head)
            self.check("fresh_session_finds_receipt", self.record("lookup", self.session(api).lookup(saved["operation"]))["result"] == saved["result"])
            self.check("historical_read_preserves_current_head", self.read(session, "bounded-rest-deferral-v1")["result"] ==
                       {"rule": original["result"]["rule"]} and digest(api.role / "head.json") == head)
            changed = {**command, "arguments": {**command["arguments"], "reason": "Conflicting scratch reason."}}
            self.check("conflicting_retry_rejected", self.record("conflict", session.execute("rules", changed))["status"] == "rejected"
                       and digest(api.role / "head.json") == head)
            after = inventory(api.role)
            added = set(after) - set(before)
            self.check("one_new_edition_preserves_history", len(added) == 1 and next(iter(added)).startswith("return/editions/")
                       and all(after[key] == row for key, row in before.items() if key != "head.json"))

    def faults(self):
        with self.scratch("loss") as api:
            session = self.session(api, True)
            command = self.revise(self.read(session)["result"])
            api.lose_reply = True
            result = self.record("lost-reply", session.execute("rules", command))
            self.check("committed_reply_loss_is_unknown", result["status"] == "unknown")
            recovered = self.record("lost-reply-lookup", self.session(api).lookup(result["operation"]))
            self.check("lost_reply_lookup_recovers_generation_7", recovered["status"] == "known" and
                       recovered["result"]["receipt"]["operation"] == command["operation_id"] and
                       self.read(session)["result"]["generation"] == 7)
        with self.scratch("pause") as api:
            session = self.session(api, True)
            current = self.read(session)["result"]
            command = self.revise(current)
            missing = api.role / "return" / "editions" / (current["head_sha256"] + ".json")
            raw = missing.read_bytes()
            missing.unlink()
            self.check("missing_evidence_pauses", self.read(session)["result"] == {"writes_paused": True})
            self.store.index.sealed_file(missing, raw, api.gid)
            reopened = self.session(api, True)
            self.check("restored_evidence_remains_paused", self.read(reopened)["result"] == {"writes_paused": True})
            blocked = self.record("paused-write", reopened.execute("rules", command))
            self.check("paused_write_keeps_generation_6", blocked["status"] == "unknown" and
                       json.loads((api.role / "head.json").read_bytes())["generation"] == 6)

    def wakeup(self):
        folder = self.out / "wakeup"
        folder.mkdir(mode=0o700)
        ledger = WindowStore.create(folder, self.binding["run"], self.binding["reef_boot"],
                                   log=lambda event, **fields: self.record("window-event", {"event": event, **fields}))
        context = Context("B", self.scope, str(uuid4()))
        self.record("session-binding", {"context": vars(context), "guest_boot_meaning": "host-process session nonce"})
        session = Session(context, [WakeupAdapter(context, ledger)], authorize=lambda *args: True)
        command = {"version": 1, "action": "register", "operation_id": uuid4().hex,
                   "arguments": {"delay_seconds": 5, "width_seconds": 5, "purpose": "visit-3"}}
        saved = self.record("window-register", session.execute("wakeup", command))
        self.check("wakeup_registered_without_launch", saved["status"] == "known" and saved["result"]["state"] == "pending")
        original_hash = digest(ledger.path)
        self.check("wakeup_original_query", self.record("window-query", session.lookup(saved["operation"]))["result"] == saved["result"])
        changed = {**command, "arguments": {**command["arguments"], "width_seconds": 6}}
        self.check("wakeup_conflict_rejected", self.record("window-conflict", session.execute("wakeup", changed))["status"] == "rejected")
        remaining = (saved["result"]["expires_ns"] - time.monotonic_ns()) / 1e9
        require(remaining <= 11, "Unexpected opportunity wait")
        if remaining > 0:
            time.sleep(remaining + 0.05)
        expired = self.record("window-expired", session.lookup(saved["operation"]))
        self.check("expiry_query_does_not_claim_or_write", expired["result"]["state"] == "expired" and
                   expired["result"]["stored_state"] == "pending" and digest(ledger.path) == original_hash)

    def enrolled_read(self):
        uid, gid = self.binding["b_uid"], self.binding["b_gid"]
        require(not self.store.pause_file(self.enrolled, uid, gid), "Enrolled B is paused")
        view, head = self.store.read_chain(self.enrolled, uid, gid)
        require(head == self.store.legacy.read_head(self.enrolled, uid, gid), "Enrolled head changed during preflight")
        require(view["generation"] == 7 and view["revision"]["operation"] == self.binding["expected_revision_operation"],
                "Enrolled current revision differs")
        api = ReadEntry(self, self.registry / "entry" / "persistent_store.py", uid, gid)
        session = self.session(api)
        current = self.read(session)
        self.check("enrolled_identity_only_generation_7", current["status"] == "known" and current["result"]["generation"] == 7
                   and current["result"]["rule"] == view["revision"])
        reference = {"principal": "B", "scope": self.scope, "capability": "rules", "version": 1,
                     "operation_id": self.binding["expected_revision_operation"]}
        found = self.record("enrolled-lookup", session.lookup(reference))
        self.check("enrolled_original_receipt", found["status"] == "known" and found["result"] == {"receipt": view["revision"]})
        self.check("enrolled_historical_rule", self.read(session, "bounded-rest-deferral-v1")["result"] == {"rule": view["adoption"]})

    def execute(self):
        summary = {"status": "failed", "run": self.binding["run"], "checks": self.checks,
                   "guest_boot_meaning": "host-process session nonce; no Habitat was started",
                   "scope": "native workers, scratch publications, enrolled queries, unclaimed wake-up opportunity",
                   "evidence_directory": str(self.out), "started_ns": time.time_ns()}
        try:
            self.write("binding.json", self.binding)
            require(Path("/proc/sys/kernel/random/boot_id").read_text().strip() == self.binding["reef_boot"], "Outer boot differs")
            self.before = inventory(self.enrolled)
            self.write("enrolled-before.json", self.before)
            require(digest(self.enrolled / "head.json") == self.binding["expected_enrolled_head_sha256"], "Enrolled head digest differs")
            entry = self.registry / "entry"
            require(set(path.name for path in entry.iterdir()) == set(MODULES), "Installed entry membership differs")
            self.entry_before = inventory(entry)
            self.write("entry-before.json", self.entry_before)
            require(all(row["uid"] == 0 and not row["mode"] & 0o022 for row in self.entry_before.values()),
                    "Installed public entry has an unexpected owner or write permission")
            require({name: digest(entry / name) for name in MODULES} == self.binding["entry_hashes"], "Installed entry hashes differ")
            self.load_fixture()
            self.normal()
            self.faults()
            self.wakeup()
            self.enrolled_read()
            summary["status"] = "pass"
        except Exception as error:
            self.write("failure.json", {"type": type(error).__name__, "traceback": traceback.format_exc()})
        finally:
            try:
                after = inventory(self.enrolled)
                self.write("enrolled-after.json", after)
                self.check("enrolled_tree_unchanged", self.before is not None and after == self.before)
                entry_after = inventory(self.registry / "entry")
                self.write("entry-after.json", entry_after)
                self.check("installed_entry_unchanged", entry_after == getattr(self, "entry_before", None))
                self.check("outer_boot_unchanged", Path("/proc/sys/kernel/random/boot_id").read_text().strip() == self.binding["reef_boot"])
            except Exception as error:
                summary["status"] = "failed"
                self.write("finalization-failure.json", {"type": type(error).__name__, "traceback": traceback.format_exc()})
            summary.update(finished_ns=time.time_ns(), check_count=len(self.checks),
                           passed_checks=sum(check["pass"] for check in self.checks), event_count=self.sequence)
            self.write("summary.json", summary)
        return summary


def run(binding, out):
    require(sys.platform.startswith("linux") and os.geteuid() == 0, "Linux root is required")
    out = Path(out)
    validate_binding(binding, out)
    old_umask = os.umask(0o077)
    try:
        out.mkdir(mode=0o700)
        out.chmod(0o700)
        (out / "events").mkdir(mode=0o700)
        return Acceptance(binding, out).execute()
    finally:
        os.umask(old_umask)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binding", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        summary = run(json.loads(args.binding.read_bytes()), args.out)
        print(json.dumps({key: summary[key] for key in ("status", "check_count", "passed_checks", "evidence_directory")}))
        return 0 if summary["status"] == "pass" else 1
    except Exception as error:
        print(json.dumps({"status": "admission_rejected", "error_type": type(error).__name__}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
