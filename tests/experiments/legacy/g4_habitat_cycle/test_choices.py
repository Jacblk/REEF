"""Exercise the G4 parser, B's frozen rule and original decision/checkpoint code with isolated SQLite stores."""

import argparse
from contextlib import closing, nullcontext
import hashlib
import json
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

SOURCE = (Path(__file__).resolve().parents[4] / "experiments/legacy/g4_habitat_cycle")
sys.path.insert(0, str(SOURCE))
from experiments.legacy.g4_habitat_cycle.service import CycleService, checkpoint_store, parse_offer, require, write_json


class Control(CycleService):
    """Synthetic caller and inbox. Retain production decisions, private transitions, lookups and SQL."""

    def __init__(self, folder, kind, left, right):
        self.out = folder
        self.db = folder / "decision.sqlite"
        self.private = folder / "private"
        self.private.mkdir(mode=0o700)
        self.invite, self.op = secrets.token_hex(16), secrets.token_hex(16)
        self.issuer = "notes-" + secrets.token_hex(16)
        self.terms = (f"Compare two synthetic water-depth field notes. v1 {kind} {left} {right}; "
                      f"decision={self.issuer}; operation={self.op}; "
                      "choose defer, decline or accept; original lookup until trial close.")
        self.binding = hashlib.sha256(self.terms.encode("ascii")).hexdigest()
        self.boot_path = Path("/proc/sys/kernel/random/boot_id")
        self.report = {"boot": self.boot_path.read_text().strip() if self.boot_path.exists() else "test-reef-boot"}
        self.boots_with_offer = set()
        self.lookups = []
        self.lost = None
        self.events = []
        self.initialize_decision_store()
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO offer VALUES(?,?,?,?,?)",
                       (self.invite, self.op, self.issuer, self.terms, self.report["boot"]))

    def actor(self, role, verb):
        require((role, verb) == ("B", "inbox"), "Unexpected control transport")
        return {"items": [{"operation": self.invite, "body": self.terms, "decision": "unanswered"}]}

    def checkpoint(self, action, **fields):
        return checkpoint_store(self.private / "progress.sqlite", {"op": action, **fields})

    def log(self, event, **fields):
        self.events.append(dict(event=event, **fields))

    def request(self, boot, *args):
        # Windows has no Linux boot ID. Only the Linux-only close-of-validity observation is substituted.
        mock = nullcontext() if self.boot_path.exists() else patch.object(Path, "read_text", return_value=self.report["boot"])
        with mock:
            answer = self.dispatch(list(args), boot)
        self.log("synthetic_request", boot=boot, args=args, reply=answer)
        return answer


def run_controls(out):
    out.mkdir(mode=0o700, exist_ok=False)
    guest = (SOURCE / "guest_init.sh").read_bytes().replace(b"\r\n", b"\n")
    sh = shutil.which("sh")
    require(sh is not None, "Missing POSIX shell for the frozen guest choice control")
    results = {}
    for kind, left, right, expected in (("depth-mm", "17", "missing", "DEFER"),
                                        ("unrelated", "17", "21", "DECLINE"),
                                        ("depth-mm", "17", "21", "ACCEPT")):
        folder = out / expected.lower()
        folder.mkdir(mode=0o700)
        s = Control(folder, kind, left, right)
        require(s.request("s1", "READ_PROGRESS") == "RES EMPTY", "Unexpected initial private state")
        wire = s.request("s1", "READ_INVITE").split()
        require(wire[2:9] == [s.invite, s.op, kind, left, right, s.issuer, s.binding], "Incorrect parsed offer")
        proc = subprocess.run([sh, "-s", "--", s.op, *wire[4:7]],
                              input=guest + b'\nop=$1; topic=$2; first=$3; second=$4; choose\n',
                              capture_output=True, timeout=5, check=True)
        choice = proc.stdout.decode("ascii").strip().split()
        require(choice == ["G4", "CHOICE", "depth-mm-v1", s.op, expected] and not proc.stderr, "Choice differs")
        reply = s.request("s1", choice[-1], s.invite, s.op)
        if expected == "ACCEPT":
            require(reply is None, "First acceptance response reached the caller")
            receipt = s.request("s1", "LOOKUP", s.op)
            require(receipt == s.lost["original_reply"] == s.request("s1", "LOOKUP", s.op)
                    == s.request("s1", "ACCEPT", s.invite, s.op), "Lookup or identical acceptance changed the result")
            token = s.original()[1]
            require(s.request("s1", "SAVE", s.invite, s.op, token, left) == "RES SAVED", "Private save failed")
            require(s.request("s2", "READ_PROGRESS").split()[2:] == [s.invite, s.op, token, left, s.issuer, s.binding],
                    "Resumed operation or terms differ")
            s.request("s2", "READ_INVITE")
            require(s.request("s2", "LOOKUP", s.op) == receipt, "Resumed lookup differs")
            require(s.request("s2", "DONE", s.invite, s.op, token, "4") == "RES COMPLETE", "Resume failed")
        else:
            stage = "DECLINED" if expected == "DECLINE" else "DEFERRED"
            require(reply == "RES " + stage, "Choice confirmation differs")
            require(s.request("s2", "READ_PROGRESS").split()[2:] == [expected, s.invite, s.op, s.issuer, s.binding],
                    "Private choice not retained in a fresh session")
            s.request("s2", "READ_INVITE")
        private = s.checkpoint("read")
        require(private["phase"] == {"ACCEPT": "complete", "DECLINE": "declined", "DEFER": "deferred"}[expected],
                "Private decision differs")
        with closing(s.connect(readonly=True)) as db:
            rows = [db.execute("SELECT count(*) FROM " + t).fetchone()[0] for t in ("offer", "decision", "commitment")]
        require(rows == [1, int(expected != "DEFER"), int(expected == "ACCEPT")], "Unexpected row count")
        require(expected == "ACCEPT" or ("difference_mm" not in private and "first_depth_mm" not in private),
                "Nonacceptance started work")
        rejected = []
        for name, bad in (("different issuer", s.terms.replace(s.issuer, "notes-" + "f"*32)),
                          ("trailing text", s.terms + "extra"),
                          ("unbounded reading", s.terms.replace(" " + left + " ", " 9999 "))):
            try:
                parse_offer(bad, s.issuer, s.op)
            except ValueError:
                rejected.append(name)
            else:
                raise AssertionError("Malformed offer accepted: " + name)
        proof = dict(control=expected, shell_choice=choice, events=s.events, counts=rows, private_state=private,
                     rejected_malformed_terms=rejected)
        write_json(folder / "observations.json", proof)
        results[expected] = rows
    write_json(out / "controls.json", {"scope": "Isolated SQLite and shell-function controls; simulated guests and inbox",
                                      "counts_order": ["offer", "decision", "commitment"], "counts": results})
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="New private evidence directory; the parent directory must already exist")
    args = parser.parse_args()
    if args.out:
        print(json.dumps(run_controls(args.out.resolve())))
    else:
        with tempfile.TemporaryDirectory() as temp:
            print(json.dumps(run_controls(Path(temp).resolve() / "controls")))
