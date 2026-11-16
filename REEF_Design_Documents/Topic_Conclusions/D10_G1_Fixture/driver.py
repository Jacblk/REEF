"""Drive the G1 synthetic fixture. A run requires an explicit case and scratch root."""

import argparse
import getpass
import json
import multiprocessing
import os
import platform
import secrets
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.dont_write_bytecode = True
import cases
import fault_cases
import fixture
import verifier


CASES = {**cases.CASES, **fault_cases.CASES}
BARRIER_SECONDS = 5
BRANCH_SECONDS = 120
SCRATCH_LIMIT = 64 * 1024 * 1024


class CaseFailure(Exception):
    """An observable result disagreed with an acceptance criterion."""


class EvidenceGap(Exception):
    """The driver could not reach or observe the required boundary."""


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def worker(pipe, db, request, parked, mode):
    """One connection owner per request. Faults target only this child process."""
    def probe(point, payload):
        pipe.send(("probe", point, payload))
        if point == parked and pipe.recv() != "continue":
            raise RuntimeError("Invalid barrier release")

    try:
        result = fixture.perform(db, request, probe)
        if mode != "drop":
            pipe.send(("reply", result))
    except Exception as exc:
        pipe.send(("error", f"{type(exc).__name__}: {exc}"))
    finally:
        pipe.close()


def write_json(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False)
        stream.write("\n")


def copy_database(source, dest, check_budget):
    def progress(status, remaining, total):
        check_budget()

    dest.touch(exist_ok=False)
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=2)) as src:
        with closing(sqlite3.connect(dest.as_uri() + "?mode=rw", uri=True, timeout=2)) as dst:
            src.backup(dst, pages=8, progress=progress, sleep=0.05)


class Branch:
    def __init__(self, work, name):
        self.work = work
        self.name = name
        self.domain = name + "-" + secrets.token_hex(8)
        self.db = work / "state.sqlite"
        self.credentials = {role: secrets.token_urlsafe(32)
                            for role in ("A", "denied", "core", "control")}
        self.deadline = time.monotonic() + BRANCH_SECONDS
        self.events = []
        self.assertions = []
        self.attempts = 0
        self.peak_sampled_bytes = 0
        self.connection_settings = None
        self.live_worker_pid = None

    def initialize(self):
        fixture.initialize(self.db, self.domain, self.credentials)
        self.store_identity = self.db_identity()
        self.reopen()
        state = self.view()
        self.check("Initial h0 binds the synthetic body and one required attachment",
                   state["head"] == "h0" and state["versions"] == [{
                       "version": "h0", "candidate": None, "adoption": True,
                       "body_sha256": verifier.digest(b"0" * 4096),
                       "part_sha256": verifier.digest(b"A" * 256),
                   }] and state["ref_by_version"] == {"h0": "part"}
                   and not state["receipts"] and not state["charges"] and not state["reserved"])

    def db_identity(self):
        st = self.db.stat()
        return (st.st_dev, st.st_ino)

    def budget(self):
        used = sum(p.stat().st_size for p in self.work.iterdir() if p.is_file())
        self.peak_sampled_bytes = max(self.peak_sampled_bytes, used)
        if used > SCRATCH_LIMIT or time.monotonic() >= self.deadline:
            raise EvidenceGap("Branch workspace or time limit reached")

    def record(self, event, **data):
        self.events.append({"sequence": len(self.events) + 1, "utc": utc(),
                            "event": event, **data})

    def check(self, label, condition, observed=None):
        self.assertions.append({"assertion": label, "attempt": self.attempts,
                                "through_event": len(self.events),
                                "verdict": "pass" if condition else "fail",
                                "observed": observed})
        if not condition:
            raise CaseFailure(label)

    def view(self):
        self.budget()
        state = verifier.observe(self.db)
        self.record("private verifier view", attempt=self.attempts, state=state)
        return state

    def reopen(self):
        # Use a normal read/write-capable connection so SQLite can settle a hot journal.
        if self.db_identity() != self.store_identity:
            raise EvidenceGap("Ordinary reopen changed store identity")
        with closing(fixture.connect(self.db)) as conn:
            row = conn.execute("SELECT domain, restored FROM state WHERE singleton=1").fetchone()
            if row[0] != self.domain:
                raise EvidenceGap("Ordinary reopen changed the bound domain")
            self.connection_settings = {
                key: conn.execute("PRAGMA " + key).fetchone()[0]
                for key in ("journal_mode", "synchronous", "foreign_keys", "page_size")
            }
        self.record("ordinary reopen", file=self.db.name, domain=row[0],
                    known_restore=bool(row[1]), settings=self.connection_settings)
        if (self.connection_settings["journal_mode"] != "delete"
                or self.connection_settings["synchronous"] != 2
                or self.connection_settings["foreign_keys"] != 1):
            raise EvidenceGap("Reopened connection does not match the bound SQLite settings")

    def snapshot(self):
        self.budget()
        copy_database(self.db, self.work / "sealed-h0.sqlite", self.budget)
        self.record("SQLite backup", source=self.db.name, image="sealed-h0.sqlite")
        self.budget()

    def restore(self):
        # All workers are joined between requests. Keep the source and backup for grading.
        target = self.work / "restored.sqlite"
        copy_database(self.work / "sealed-h0.sqlite", target, self.budget)
        result = self._request({"action": "hold_restore"}, actor="control", db=target)
        self.check("import fenced before the target serves Agent calls", result["status"] == "ok")
        self.db = target
        self.store_identity = self.db_identity()
        self.reopen()

    def call(self, action, actor="A", **fields):
        result = self._request({"action": action, **fields}, actor)
        if action == "query" and result["status"] in ("committed", "unknown"):
            state = self.view()
            if state["held"]:
                admission = "held after known restore"
            elif not state["window_open"]:
                admission = "original acceptance window closed"
            elif not state["write_grant"]:
                admission = "current write grant withdrawn"
            else:
                admission = "subject to current publication checks"
            self.record("private verifier assessment of lookup", attempt=self.attempts,
                        call_disposition="authorized lookup", past_outcome=result["status"],
                        future_admission=admission, original_receipt=result.get("receipt"),
                        current_view={"head": result.get("head"), "freshness": result.get("freshness")},
                        query_scope={"domain": self.domain, "op": fields["op"],
                                     "window_endpoint_utc": state["expiry"],
                                     "complete_history_proven": False},
                        obligations={"reserved": state["reserved"], "local_charges": state["charges"],
                                     "off_machine_protection": "unmeasured"})
        return result

    def drop(self, action, point, actor="A", **fields):
        return self._request({"action": action, **fields}, actor, point, "drop")

    def fault(self, request, point, observe_callback=None):
        return self._request(request, "A", point, "kill", observe_callback)

    def prepare(self, candidate="c1", body=b"1" * 4096):
        operations = [
            ("open", {"correlation": "open-" + candidate}, "received"),
            ("append", {"field": "body", "offset": 0, "data": body}, "appended"),
            ("append", {"field": "part", "offset": 0, "data": b"A" * 256}, "appended"),
            ("seal", {"correlation": "seal-" + candidate}, "sealed"),
        ]
        for action, fields, expected in operations:
            result = self.call(action, candidate=candidate, **fields)
            self.check(f"prepare {candidate}: {action} {fields.get('field', '')}".rstrip(),
                       result["status"] == expected, result["status"])

    def _request(self, fields, actor, parked=None, mode="reply", callback=None, db=None):
        self.budget()
        self.attempts += 1
        request = {**fields, "domain": self.domain, "token": self.credentials[actor],
                   "attempt": f"{self.name}/{self.attempts}"}
        inputs = {k: v for k, v in fields.items() if k != "data"}
        if "data" in fields:
            inputs.update(byte_length=len(fields["data"]), sha256=verifier.digest(fields["data"]))
        self.record("request", actor=actor, attempt=request["attempt"], fields=inputs)
        ctx = multiprocessing.get_context("spawn")
        parent, child = ctx.Pipe()
        proc = ctx.Process(target=worker, args=(child, db or self.db, request, parked, mode))
        intentional_cut = False
        try:
            proc.start()
            self.live_worker_pid = proc.pid
            self.record("worker started", pid=proc.pid, attempt=request["attempt"])
            child.close()
            stop_at = min(self.deadline, time.monotonic() + BARRIER_SECONDS)
            reached = None
            while parent.poll(max(0.0, stop_at - time.monotonic())):
                try:
                    message = parent.recv()
                except EOFError:
                    if mode == "drop" and reached is not None:
                        proc.join(max(0.0, stop_at - time.monotonic()))
                        if proc.exitcode == 0:
                            self.record("caller EOF", attempt=request["attempt"], delivered=False)
                            return reached
                    raise EvidenceGap("Unexpected worker disconnect")
                if message[0] == "error":
                    raise EvidenceGap(message[1])
                if message[0] == "reply":
                    if mode != "reply":
                        raise CaseFailure("Caller received a reply at a suppressed boundary")
                    self.record("reply", attempt=request["attempt"], result=message[1])
                    return message[1]
                kind, point, payload = message
                if kind != "probe":
                    raise EvidenceGap("Unknown worker message")
                self.record("writer probe", attempt=request["attempt"], point=point, writer=payload)
                if point in ("E4", "E5", "E6") and (
                        payload.get("journal_mode") != "delete" or payload.get("synchronous") != 2):
                    raise EvidenceGap("Writer settings differ from the bound backend")
                if point != parked:
                    continue
                reached = payload
                if callback:
                    callback(payload)
                if mode == "kill":
                    intentional_cut = True
                    proc.kill()
                    proc.join(BARRIER_SECONDS)
                    if proc.exitcode in (None, 0):
                        raise EvidenceGap("Worker termination not established")
                    self.record("process cut", point=point, pid=proc.pid, exitcode=proc.exitcode,
                                attempt=request["attempt"], delivered=False)
                    return reached
                if mode == "drop":
                    self.record("committed view before reply suppression", state=self.view())
                parent.send("continue")
            raise EvidenceGap(f"Timed out waiting for {parked or 'reply'}")
        finally:
            child.close()
            if proc.pid is not None:
                failed = sys.exc_info()[0] is not None
                proc.join(0.1 if failed else BARRIER_SECONDS)
                forced_exit = proc.is_alive()
                if forced_exit:
                    proc.kill()
                    proc.join(BARRIER_SECONDS)
                parent.close()
                if proc.is_alive():
                    raise EvidenceGap("Fixture worker did not exit")
                exitcode = proc.exitcode
                proc.close()
                self.live_worker_pid = None
                if not failed and (forced_exit or (exitcode != 0 and not intentional_cut)):
                    raise EvidenceGap(f"Unexpected worker shutdown (exit code {exitcode})")
            else:
                parent.close()


def run_branch(folder, name):
    work = folder / name
    work.mkdir(mode=0o700)
    branch = Branch(work, name)
    verdict, reason = "pass", None
    try:
        branch.initialize()
        CASES[name](branch)
        branch.view()
        if not branch.assertions:
            raise EvidenceGap("Branch made no assertions")
    except CaseFailure as exc:
        verdict, reason = "fail", str(exc)
    except KeyboardInterrupt:
        verdict, reason = "blocked", "Operator interrupted the branch"
    except (EvidenceGap, sqlite3.Error, OSError) as exc:
        verdict, reason = "insufficient evidence", f"{type(exc).__name__}: {exc}"
    except Exception as exc:
        verdict, reason = "blocked", f"{type(exc).__name__}: {exc}"
    closeout = ("Workers joined." if branch.live_worker_pid is None
                else f"Worker exit unverified: PID {branch.live_worker_pid}.")
    report = {"case": name, "scope": "local synthetic G1", "verdict": verdict, "reason": reason,
              "domain": branch.domain, "settings": branch.connection_settings,
              "peak_sampled_work_bytes": branch.peak_sampled_bytes, "attempts": branch.attempts,
              "assertions": branch.assertions, "events": branch.events,
              "closeout": closeout + " Operator retains scratch and evidence for review."}
    # Grader data stays in parent memory while this branch's service is running.
    evidence = folder / "evidence" / (name + ".json")
    payload = (json.dumps(report, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    used = sum(p.stat().st_size for p in work.iterdir() if p.is_file())
    if used + len(payload) > SCRATCH_LIMIT:
        gap = f"Evidence export exceeds budget ({used} workspace + {len(payload)} evidence bytes)"
        reason = f"{reason}. {gap}" if reason else gap
        if verdict == "pass":
            verdict = "insufficient evidence"
        # The run index records the gap without writing an oversized branch file.
    else:
        with evidence.open("xb") as stream:
            stream.write(payload)
    return {"case": name, "verdict": verdict, "reason": reason,
            "workspace_bytes_at_close": used,
            "evidence_bytes": evidence.stat().st_size if evidence.exists() else 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="list available branches")
    parser.add_argument("--case", choices=["all", "X01", "X05", "X06", *CASES])
    parser.add_argument("--scratch-root", type=Path, help="existing private parent outside design archive")
    args = parser.parse_args()
    if args.list:
        print("\n".join(CASES))
        return 0
    if not args.case or not args.scratch_root:
        parser.error("a run needs both --case and --scratch-root; refer to BINDINGS.md")
    root = args.scratch_root.resolve(strict=True)
    archive = Path(__file__).resolve().parents[2]
    if not root.is_dir() or root.is_relative_to(archive):
        parser.error("scratch root must be a directory outside REEF_Design_Documents")
    folder = Path(tempfile.mkdtemp(prefix="g1-", dir=root))
    (folder / "evidence").mkdir(mode=0o700)
    selected = [k for k in CASES if args.case in ("all", k, k.split(".")[0])]
    write_json(folder / "binding.json", {
        "utc": utc(), "operator": getpass.getuser(), "hostname": platform.node(),
        "python": sys.version, "executable": sys.executable, "sqlite": sqlite3.sqlite_version,
        "platform": platform.platform(), "work": str(folder), "selection": selected,
        "barrier_seconds": BARRIER_SECONDS, "branch_seconds": BRANCH_SECONDS,
        "scratch_bytes_per_branch": SCRATCH_LIMIT, "object_bytes": 4352,
        "result_and_acceptance_window_seconds": fixture.WINDOW_SECONDS, "window_clock": "same-boot monotonic",
        "cleanup_owner": getpass.getuser(), "cleanup_due_utc": (
            datetime.now(timezone.utc) + timedelta(hours=24)).isoformat(timespec="seconds"),
        "credential_roles": ["A", "denied", "core", "control"],
        "verifier": "separate read-only SQLite connection; grader proof retained in parent during branch",
        "evidence_directory": str(folder / "evidence"),
        "source_sha256": {p.name: verifier.digest(p.read_bytes())
                          for p in sorted(Path(__file__).parent.glob("*.py"))},
        "start_method": "spawn", "pid": os.getpid(),
    })
    print(f"Run directory: {folder}", flush=True)
    results = []
    for name in selected:
        result = run_branch(folder, name)
        results.append(result)
        print(f"{name}: {result['verdict']}", flush=True)
        if result["verdict"] != "pass":
            break
    attempted = {row["case"] for row in results}
    results.extend({"case": name, "verdict": "not run"} for name in selected if name not in attempted)
    write_json(folder / "results.json", results)
    return 0 if all(row["verdict"] == "pass" for row in results) else 1


if __name__ == "__main__":
    sys.exit(main())
