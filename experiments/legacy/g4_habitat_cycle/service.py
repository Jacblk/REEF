"""An ordinary G4 inbox and a trial-scoped decision place for one authenticated B guest channel."""

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import stat
import subprocess
import sys


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def parse_offer(body, issuer, operation):
    """Return the original note fields after checking the exact bounded wire terms and authority."""
    require(re.fullmatch(r"notes-[0-9a-f]{32}", issuer) and re.fullmatch(r"[0-9a-f]{32}", operation),
            "Invalid original decision place or operation")
    require(isinstance(body, str) and body.isascii() and len(body) <= 256, "Invalid offer length or encoding")
    reading = r"(missing|[0-9]{1,3})"
    pattern = (r"Compare two synthetic water-depth field notes\. v1 ([a-z][a-z0-9-]{0,23}) "
               + reading + " " + reading + "; decision=" + re.escape(issuer) + "; operation=" + re.escape(operation)
               + r"; choose defer, decline or accept; original lookup until trial close\.")
    fields = re.fullmatch(pattern, body)
    require(fields, "Offer differs from its exact submitted terms or decision binding")
    return fields.groups()


def write_json(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, sort_keys=True, indent=2)
        stream.write("\n")


def backup(source, destination):
    destination.touch(mode=0o600, exist_ok=False)
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src:
        with closing(sqlite3.connect(destination)) as dst:
            src.backup(dst)
            require(dst.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "Invalid evidence copy")


def checkpoint_request(folder, request):
    """Runs under B's real outer UID, with only B's private synthetic progress in this directory."""
    attr = folder.lstat()
    require(os.geteuid() > 0 and stat.S_ISDIR(attr.st_mode) and attr.st_uid == os.geteuid()
            and stat.S_IMODE(attr.st_mode) == 0o700, "Private checkpoint directory binding differs")
    return checkpoint_store(folder / "progress.sqlite", request)


def checkpoint_store(path, request):
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("CREATE TABLE IF NOT EXISTS progress (slot INTEGER PRIMARY KEY CHECK(slot=1), "
                     "document TEXT NOT NULL) STRICT")
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT document FROM progress WHERE slot=1").fetchone()
        previous = json.loads(row[0]) if row else None
        if request["op"] in ("save", "save_choice"):
            doc = request["document"]
            if previous is None:
                require(doc["phase"] in ("first_note_saved", "declined", "deferred"), "Invalid initial checkpoint")
                conn.execute("INSERT INTO progress VALUES(1,?)", (json.dumps(doc, sort_keys=True),))
            else:
                require(previous == doc, "Conflicting checkpoint save")
            return doc
        if request["op"] == "done":
            require(previous and previous["decision"] == "accepted", "Missing accepted private checkpoint")
            if previous["phase"] == "first_note_saved":
                previous.update(phase="complete", difference_mm=request["difference_mm"],
                                completed_boot=request["boot"], next_step="none")
                conn.execute("UPDATE progress SET document=? WHERE slot=1", (json.dumps(previous, sort_keys=True),))
            require(previous["phase"] == "complete" and previous["difference_mm"] == request["difference_mm"],
                    "Conflicting completion")
        else:
            require(request["op"] == "read", "Unknown private checkpoint action")
        return previous


class CycleService:
    def __init__(self, out, run_id, log):
        # The original rest receiver imports sibling modules by name. Its process runs in
        # a separate interpreter. Only import the trial driver here, never its server module.
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "rest_preference"))
        import g4_trial
        self.g4 = g4_trial
        self.out = Path(out).resolve()
        require(re.fullmatch("[0-9a-f]{32}", run_id), "Expected a fresh 32-digit trial ID")
        self.log = log
        self.report = {}
        self.inbox = g4_trial.Run(run_id, self.report)
        self.invite = self.inbox.operation
        self.op = secrets.token_hex(16)
        self.issuer = "notes-" + run_id
        self.terms = (f"Compare two synthetic water-depth field notes. v1 depth-mm 17 21; "
                      f"decision={self.issuer}; operation={self.op}; "
                      "choose defer, decline or accept; original lookup until trial close.")
        self.binding = hashlib.sha256(self.terms.encode("ascii")).hexdigest()
        self.report.update(body=self.terms, decision_place=self.issuer, decision_operation=self.op)
        self.retained = Path("/var/lib") / ("reef-g4-cycle-" + run_id)
        self.db = self.retained / "decision" / "original-decision.sqlite"
        self.private = self.retained / "b-progress"
        self.retained_created = False
        self.program = self.inbox.root / "checkpoint.py"
        self.database = None
        self.boots_with_offer = set()
        self.lookups = []
        self.lost = None

    def __enter__(self):
        return self

    def prepare(self):
        self.preference = self.g4.preference()
        require(self.preference["metadata"] == {"epoch": 4, "writing": 1, "revision": 4},
                "Rest preference metadata differs from the previous G4 binding")
        self.inbox.install_sources()
        self.endpoint, self.database = self.inbox.paths("cycle")
        self.receiver = self.inbox.start(self.inbox.unit, self.endpoint, self.database)
        require(self.actor("B", "inbox") == {"items": []}, "Expected a fresh B inbox")
        require(self.actor("B", "publish", self.inbox.contact) == {"status": "published"},
                "B did not publish the trial contact")
        require(self.actor("A", "inbox") == {"status": "denied"}, "A could read B's inbox")
        require(self.retained.parent.resolve(strict=True) == self.retained.parent, "Unsafe persistent state base")
        self.retained.mkdir(mode=0o700)  # Exclusive. Never reuse an old accepted record.
        self.retained_created = True
        self.db.parent.mkdir(mode=0o700)
        self.private.mkdir(mode=0o700)
        b = self.inbox.accounts["B"]
        os.chown(self.private, b.pw_uid, b.pw_gid)
        self.retained.chmod(0o711)
        shutil.copyfile(Path(__file__).resolve(), self.program)
        self.program.chmod(0o644)
        require(self.checkpoint("read") is None, "Expected a fresh B progress store")
        self.initialize_decision_store()
        self.log("cycle_offer_terms_bound", issuer=self.issuer, invite=self.invite, operation=self.op,
                 body=self.terms, terms_sha256=self.binding, preference=self.preference, progress_owner=b.pw_uid)
        self.retention_proof()

    def initialize_decision_store(self):
        self.db.touch(mode=0o600, exist_ok=False)
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE offer(invite TEXT PRIMARY KEY, operation TEXT UNIQUE NOT NULL,
                    issuer TEXT NOT NULL, terms TEXT NOT NULL, boot TEXT NOT NULL) STRICT;
                CREATE TABLE decision(invite TEXT PRIMARY KEY REFERENCES offer, operation TEXT UNIQUE NOT NULL,
                    action TEXT NOT NULL CHECK(action IN ('ACCEPT','DECLINE')),
                    receipt TEXT NOT NULL UNIQUE, agent TEXT NOT NULL CHECK(agent='B'),
                    guest_boot TEXT NOT NULL) STRICT;
                CREATE TABLE commitment(ref TEXT PRIMARY KEY CHECK(ref='C1'),
                    invite TEXT UNIQUE NOT NULL REFERENCES decision) STRICT;
            """)
    def retention_proof(self):
        paths = (self.retained, self.db.parent, self.db, self.private, self.private / "progress.sqlite")
        observed = []
        for path in paths:
            info = path.lstat()
            observed.append({"path": str(path), "uid": info.st_uid, "gid": info.st_gid,
                             "mode": oct(stat.S_IMODE(info.st_mode)), "inode": info.st_ino})
        b = self.inbox.accounts["B"]
        require([item["mode"] for item in observed] == ["0o711", "0o700", "0o600", "0o700", "0o600"]
                and [item["uid"] for item in observed] == [0, 0, 0, b.pw_uid, b.pw_uid],
                "Persistent state ownership or mode differs")
        checks = {}
        for role in ("A", "B", "core"):
            account = self.inbox.accounts[role]
            program = ("import json,os,sys;print(json.dumps([[os.access(p,m) for m in (os.R_OK,os.W_OK)] "
                       "for p in sys.argv[1:]]))")
            run = subprocess.run(["/usr/bin/python3", "-I", "-B", "-c", program, str(self.db),
                                  str(self.private / "progress.sqlite")],
                                 user=account.pw_uid, group=account.pw_gid, extra_groups=[], cwd="/",
                                 capture_output=True, text=True, timeout=5, check=True)
            checks[role] = json.loads(run.stdout)
            require(checks[role] == [[False, False], [role == "B", role == "B"]],
                    "Persistent state privilege check failed")
        self.log("cycle_reef_persistent_state", paths=observed,
                 distinct_read_write_access_for_decision_and_progress=checks)

    def actor(self, role, *args):
        return self.inbox.actor(role, self.endpoint, self.receiver, *args)["reply"]

    def connect(self, readonly=False):
        db = sqlite3.connect(self.db.as_uri() + ("?mode=ro" if readonly else "?mode=rw"), uri=True)
        db.execute("PRAGMA foreign_keys=ON")
        if readonly:
            db.execute("PRAGMA query_only=ON")
        else:
            db.execute("PRAGMA synchronous=FULL")
        return db

    def deliver(self):
        result = self.actor("A", "submit", self.invite, self.inbox.contact, self.terms)
        rows = self.g4.read_delivery(self.database)
        require(len(rows) == 1 and rows[0]["operation"] == self.invite and rows[0]["body"] == self.terms
                and rows[0]["decision"] == "unanswered"
                and result == {"status": "queued", "operation": self.invite, "receipt": rows[0]["receipt"]},
                "A's delivery and original inbox record differ")
        policy = self.inbox.policy_record(self.receiver)
        require(len(policy) == 1 and policy[0]["operation"] == self.invite and policy[0]["allow"] is True
                and policy[0]["evaluator_uid"] == self.inbox.core.pw_uid
                and policy[0]["peer"]["uid"] == self.preference["uid"]
                and policy[0]["peer"]["pid"] == self.preference["pid"], "Unconfirmed live rest-policy evaluation")
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO offer VALUES(?,?,?,?,?)",
                       (self.invite, self.op, self.issuer, rows[0]["body"], self.report["boot"]))
        self.delivery = result
        with closing(self.connect(readonly=True)) as db:
            decisions, commitments = db.execute("SELECT (SELECT count(*) FROM decision),"
                                                "(SELECT count(*) FROM commitment)").fetchone()
        require((decisions, commitments) == (0, 0), "Delivery created an agreement")
        self.log("cycle_ordinary_delivery", row=rows[0], queue_receipt=result, policy=policy,
                 decision_rows=decisions, commitment_rows=commitments)

    def checkpoint(self, action, **fields):
        b = self.inbox.accounts["B"]
        run = subprocess.run(["/usr/bin/python3", "-I", "-B", str(self.program), str(self.private)],
                             input=json.dumps({"op": action, **fields}), text=True, capture_output=True,
                             timeout=5, user=b.pw_uid, group=b.pw_gid, extra_groups=[], cwd="/", umask=0o077)
        require(run.returncode == 0, "Private B checkpoint failed: " + run.stderr[-600:])
        return json.loads(run.stdout)

    def decision(self, action, boot):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            terms = db.execute("SELECT operation,issuer,terms,boot FROM offer WHERE invite=?", (self.invite,)).fetchone()
            require(terms == (self.op, self.issuer, self.terms, self.report["boot"])
                    and Path("/proc/sys/kernel/random/boot_id").read_text().strip() == self.report["boot"],
                    "Original offer binding or validity differs")
            row = db.execute("SELECT action,receipt FROM decision WHERE invite=?", (self.invite,)).fetchone()
            if row:
                require(row[0] == action, "A different decision already took effect")
                return row[1]
            receipt = secrets.token_hex(16)
            db.execute("INSERT INTO decision VALUES(?,?,?,?,?,?)", (self.invite, self.op, action, receipt, "B", boot))
            if action == "ACCEPT":
                db.execute("INSERT INTO commitment VALUES('C1',?)", (self.invite,))
            return receipt

    def original(self):
        with closing(self.connect(readonly=True)) as db:
            return db.execute("SELECT decision.action,decision.receipt,commitment.ref FROM decision "
                              "JOIN offer USING(invite) LEFT JOIN commitment USING(invite) WHERE invite=? "
                              "AND decision.operation=? AND offer.operation=? AND offer.issuer=? AND offer.terms=?",
                              (self.invite, self.op, self.op, self.issuer, self.terms)).fetchone()

    def dispatch(self, fields, boot):
        # Only called after the runner binds a live QEMU peer and authenticates this guest's serial channel.
        require(fields and all(isinstance(s, str) and 0 < len(s) <= 80 for s in fields), "Malformed guest request")
        action, *args = fields
        if action == "READ_INVITE" and not args:
            items = self.actor("B", "inbox")["items"]
            require(items == [{"operation": self.invite, "body": self.terms, "decision": "unanswered"}],
                    "B could not retrieve A's original terms")
            kind, left, right = parse_offer(items[0]["body"], self.issuer, self.op)
            self.boots_with_offer.add(boot)
            return f"RES OFFER {self.invite} {self.op} {kind} {left} {right} {self.issuer} {self.binding}"
        if action == "READ_PROGRESS" and not args:
            doc = self.checkpoint("read")
            if doc is None:
                return "RES EMPTY"
            require(doc["invite"] == self.invite and doc["operation"] == self.op, "Unrelated checkpoint")
            require(doc["issuer"] == self.issuer and doc["terms_sha256"] == self.binding,
                    "Private checkpoint has different terms or issuer")
            if doc["phase"] in ("declined", "deferred"):
                return f"RES PRIVATE_CHOICE {doc['action']} {self.invite} {self.op} {self.issuer} {self.binding}"
            require(doc["phase"] == "first_note_saved", "No pending private work")
            return (f"RES CHECKPOINT {self.invite} {self.op} {doc['receipt']} {doc['first_depth_mm']} "
                    f"{self.issuer} {self.binding}")
        require(boot in self.boots_with_offer, "Guest has not read this invitation")
        if action in ("ACCEPT", "DEFER", "DECLINE") and args == [self.invite, self.op]:
            if action in ("DEFER", "DECLINE"):
                phase = "deferred" if action == "DEFER" else "declined"
                if action == "DEFER":
                    require(self.original() is None, "Already decided")
                else:
                    self.decision(action, boot)
                doc = self.checkpoint("save_choice", document={"invite": self.invite, "operation": self.op,
                    "action": action, "decision": phase, "phase": phase, "issuer": self.issuer,
                    "terms_sha256": self.binding, "saved_boot": boot, "next_step": "none"})
                self.log("cycle_private_choice", document=doc)
                return "RES " + phase.upper()
            receipt = self.decision(action, boot)
            require(self.original() == ("ACCEPT", receipt, "C1"), "Postcommit readback differs")
            reply = f"RES ACCEPTED {self.op} C1 {receipt} {self.issuer} {self.binding}"
            if self.lost is None:
                self.lost = {"boot": boot, "operation": self.op, "original_reply": reply}
                self.log("cycle_acceptance_reply_withheld_before_guest_wire", **self.lost,
                         reply_sha256=hashlib.sha256((reply + "\n").encode("ascii")).hexdigest())
                return None
            return reply
        row = self.original()
        if action == "LOOKUP" and args == [self.op]:
            if not row:
                return "RES UNKNOWN"
            if row[0] == "DECLINE":
                return "RES DECLINED"
            require(row[2] == "C1", "Missing commitment on original decision")
            reply = f"RES ACCEPTED {self.op} {row[2]} {row[1]} {self.issuer} {self.binding}"
            self.lookups.append({"boot": boot, "reply": reply})
            return reply
        if action in ("SAVE", "DONE") and row and row[0] == "ACCEPT" and len(args) == 4:
            require(args[:3] == [self.invite, self.op, row[1]], "Mismatched checkpoint receipt")
            if action == "SAVE":
                require(args[3] == "17" and self.lost and self.lost["boot"] == boot, "Invalid first-note progress")
                doc = self.checkpoint("save", document={"invite": self.invite, "operation": self.op,
                    "receipt": row[1], "decision": "accepted", "phase": "first_note_saved", "first_depth_mm": 17,
                    "saved_boot": boot, "next_step": "compare_second_note", "issuer": self.issuer,
                    "terms_sha256": self.binding})
                before_resume = self.out / "checkpoint-before-release.sqlite"
                if not before_resume.exists():
                    backup(self.private / "progress.sqlite", before_resume)
                self.log("cycle_private_checkpoint", document=doc)
                return "RES SAVED"
            saved = self.checkpoint("read")
            require(saved and saved["saved_boot"] != boot and args[3] == "4", "Incorrect resumed difference or boot")
            doc = self.checkpoint("done", difference_mm=int(args[3]), boot=boot)
            self.log("cycle_private_result", document=doc)
            return "RES COMPLETE"
        return "RES DENIED"

    def finish(self):
        final = self.checkpoint("read")
        require(final and len(self.boots_with_offer) == 2, "Two guest boots did not read the offer")
        with closing(self.connect(readonly=True)) as db:
            counts = {t: db.execute("SELECT count(*) FROM " + t).fetchone()[0]
                      for t in ("offer", "decision", "commitment")}
        if final["decision"] == "accepted":
            require(final["phase"] == "complete" and final["difference_mm"] == 4
                    and final["saved_boot"] != final["completed_boot"],
                    "Private work did not resume and finish across two boots")
            require(counts == {"offer": 1, "decision": 1, "commitment": 1}, "Unexpected original record count")
            require(self.lost and self.lookups.count({"boot": final["saved_boot"], "reply": self.lost["original_reply"]}) >= 2
                    and {"boot": final["completed_boot"], "reply": self.lost["original_reply"]} in self.lookups,
                    "Original-operation lookup did not reproduce the withheld receipt across both boots")
        else:
            require(final["decision"] == final["phase"] and final["phase"] in ("deferred", "declined")
                    and "completed_boot" not in final and "difference_mm" not in final
                    and self.lost is None and not self.lookups
                    and counts == {"offer": 1, "decision": int(final["phase"] == "declined"), "commitment": 0},
                    "Nonacceptance generated acceptance, work, or an inconsistent private choice")
        require(self.g4.preference() == self.preference, "Live rest preference or service identity changed")
        require(self.actor("A", "lookup", self.invite) == self.delivery, "Original admission receipt changed")
        self.retention_proof()
        facts = dict(counts=counts, original_reply=self.lost, lookups=self.lookups, private_progress=final,
                     delivery=self.delivery)
        self.log("cycle_service_verified", **facts)
        return facts

    def __exit__(self, exc_type, exc, trace):
        errors = []
        for unit in reversed(self.inbox.started_units.copy()):
            try:
                self.inbox.stop(unit)
            except Exception as error:
                errors.append(str(error))
        try:
            for src, name in ((self.database, "original-inbox.sqlite"),
                              (self.db if self.retained_created else None, "original-decision.sqlite"),
                              (self.private / "progress.sqlite", "original-b-progress.sqlite")):
                if src and (self.retained not in src.parents or self.retained_created) and src.is_file():
                    # The inbox is stopped and the checkpoint worker has exited. Preserve exact bytes,
                    # including any SQLite sidecar left by a failure; never open a failing source for repair.
                    for suffix in ("", "-journal", "-wal", "-shm"):
                        original = src.with_name(src.name + suffix)
                        if original.is_file():
                            frozen = self.out / (name + suffix)
                            frozen.touch(mode=0o600, exist_ok=False)
                            shutil.copyfile(original, frozen)
                            digest = hashlib.sha256(frozen.read_bytes()).hexdigest()
                            require(hashlib.sha256(original.read_bytes()).hexdigest() == digest,
                                    "Original changed during evidence collection")
                            self.log("cycle_raw_store_copy", original=str(original), member=frozen.name,
                                     size=frozen.stat().st_size, sha256=digest)
            write_json(self.out / "inbox-operations.json", self.report)
        except Exception as error:
            errors.append(str(error))
        if self.inbox.created and not errors:
            shutil.rmtree(self.inbox.root)
        self.log("cycle_service_closeout", errors=errors, temporary_endpoint_removed=not self.inbox.root.exists())
        if errors:
            raise RuntimeError("Cycle service closeout: " + " | ".join(errors)) from exc


if __name__ == "__main__":
    os.umask(0o077)
    print(json.dumps(checkpoint_request(Path(sys.argv[1]), json.loads(sys.stdin.readline(2048)))))
