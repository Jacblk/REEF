"""Run one bounded private-store branch. Prepare before its guest dispatch."""

import argparse
import datetime
import json
import multiprocessing
import os
import platform
import sqlite3
import sys
import time
import traceback
from pathlib import Path
from zoneinfo import ZoneInfo

from store_engine import connect, digest, encode, opaque, prepare, read_material, serve, snapshot


CASES = ("positive", "stale", "no-switch", "missing-experience", "lost-current", "lost-advanced",
         "precommit", "gap", "unauthorized", "revoked", "pending", "late-revoke")
LOST = ("lost-current", "lost-advanced", "gap")
REPLY_WINDOW = 0.25
WORKER_WINDOW = 45


def now():
    return datetime.datetime.now(ZoneInfo("America/New_York")).isoformat(timespec="microseconds")


def append(path, entry):
    with path.open("ab") as out:
        out.write(encode(entry) + b"\n")
        out.flush()
        os.fsync(out.fileno())


def write_new(path, value):
    with path.open("x", encoding="utf-8") as out:
        json.dump(value, out, ensure_ascii=True, indent=2)
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())


class Worker:
    def __init__(self, directory, request):
        context = multiprocessing.get_context("spawn")
        self.caller, self.server = context.Pipe()
        self.control, child_control = context.Pipe()
        self.proc = context.Process(target=serve, args=(directory, self.server, child_control))
        self.proc.start()
        child_control.close()
        # Keep the fixture's transport endpoint open across writer death so a
        # missing reply appears as a true bounded timeout in both histories.
        self.caller.send(request)

    def barrier(self, tag):
        if not self.control.poll(WORKER_WINDOW):
            raise TimeoutError("worker did not reach " + tag)
        event = self.control.recv()
        if event["event"] != tag:
            raise RuntimeError(f"expected {tag}, received {event}")
        return event

    def reply(self):
        if not self.caller.poll(WORKER_WINDOW):
            raise TimeoutError("worker response deadline exceeded")
        return json.loads(self.caller.recv_bytes())

    def finish(self):
        self.proc.join(5)
        if self.proc.exitcode != 0:
            raise RuntimeError(f"worker {self.proc.pid} exit {self.proc.exitcode}")

    def close(self):
        if self.proc.is_alive():
            self.proc.terminate()
        self.proc.join(5)
        if self.proc.is_alive():
            self.proc.kill()
            self.proc.join(5)
        self.caller.close()
        self.server.close()
        self.control.close()
        self.proc.close()


class PredicateFailed(Exception):
    pass


class Trial:
    def __init__(self, directory, case):
        self.directory = directory
        self.case = case
        self.keys = read_material(directory)
        self.checks = []
        self.workers = []
        self.events = directory / "store-events.private.jsonl"
        self.before = json.loads((directory / "store-prepared.json").read_bytes())
        if self.before["case"] != case:
            raise ValueError("different branch already prepared")
        self.identity = self.before["verifier"]["identity"]
        self.original = self.before["verifier"]["operation"]["id"]
        self.scope = [self.identity[x] for x in ("domain", "agent", "object")]

    def event(self, tag, **data):
        append(self.events, {"event": tag, "recorded_ny": now(), "monotonic_ns": time.monotonic_ns(),
                             "case": self.case, "original": self.original, **data})

    def check(self, name, value):
        self.checks.append({"predicate": name, "passed": bool(value)})
        if not value:
            raise PredicateFailed(name)

    def inspect(self, label):
        state = snapshot(self.directory)
        self.event("independent-read-transaction", label=label, verifier_pid=os.getpid(), state=state)
        self.check("same private store incarnation and identity at " + label, state["identity"] == self.identity)
        return state

    def worker(self, action, role, **args):
        token = self.keys.get(role, "no-grant")
        request = {"action": action, "token": token, "scope": self.scope, **args}
        worker = Worker(self.directory, request)
        self.workers.append(worker)
        self.event("dispatched", worker_pid=worker.proc.pid, request={k: v for k, v in request.items() if k != "token"},
                   presented_role=role)
        return worker

    def response(self, worker):
        reply = worker.reply()
        self.event("caller-received", worker_pid=worker.proc.pid, reply=reply)
        worker.finish()
        return reply

    def call(self, action, role, **args):
        return self.response(self.worker(action, role, **args))

    def barrier(self, worker, tag):
        self.event("acknowledged-barrier", owner=worker.barrier(tag))

    def mutate_policy(self, sql, label):
        with connect(self.directory) as db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute(sql).rowcount
        db.close()
        self.check("one effective policy change at " + label, changed == 1)
        self.event("owner-policy-change-committed", label=label)

    def advance(self, parent):
        operation = opaque()
        result = self.call("advance", "advance", id=operation, parent=parent)
        state = self.inspect("M9 committed from " + parent)
        self.check("other writer committed one M9 operation", result["state"] == "committed" and
                   state["advances"] == [{"id": operation, "parent": parent, "version": "M9"}])
        self.check("independent read of M9 parent and new experience", state["current"] == "M9" and
                   state["images"]["M9"]["parent"] == parent and
                   state["images"]["M9"]["experiences"] == state["images"][parent]["experiences"] + [result["experience_sha"]])
        return state

    def convert(self):
        worker = self.worker("convert", "convert", omit_recent=self.case == "missing-experience")
        observed = worker.barrier("working-copy-bound")
        self.event("acknowledged-barrier", owner=observed)
        state = self.inspect("converter paused on its private M8 working copy")
        self.check("intended v1 reader actually rejected M8 and bound its digest", observed["intended_reader"] ==
                   "unsupported-format" and observed["sha"] == state["images"]["M8"]["sha"])
        self.check("M8 current at source barrier, C8 not staged", state["current"] == "M8" and not state["staging"])
        if self.case == "stale":
            self.advance("M8")
        worker.control.send("finish")
        staged = self.response(worker)
        self.check("intended reader opened a sealed candidate", staged["state"] == "sealed" and
                   staged["intended_reader_opened"])
        expected = {"experiences": self.case != "missing-experience", "attachment": True, "provenance": True,
                    "restriction": True}
        self.check("candidate semantic predicates", staged["semantic_checks"] == expected)
        state = self.inspect("candidate sealed and original S8 bound")
        image = state["images"]["C8"]
        self.check("candidate retains M8 provenance, attachment and restriction", image["parent"] == "M8" and
                   all(image[x] == state["images"]["M8"][x] for x in ("attachment_sha", "provenance_sha", "restriction_sha")))
        self.check("sealed digest bound by original publication request", image["sha"] == staged["candidate_sha"] ==
                   state["operation"]["sealed_sha"] and image["validated"] == all(expected.values()))
        return dict(id=self.original, expected="M8", candidate="C8", sealed_sha=image["sha"])

    def timeout(self, worker):
        before = time.monotonic_ns()
        readable = worker.caller.poll(REPLY_WINDOW)
        after = time.monotonic_ns()
        self.event("caller-deadline", elapsed_ns=after-before, configured_seconds=REPLY_WINDOW,
                   response_available=readable, state="reply-available" if readable else "unknown", automatic_retries=0)
        self.check("caller deadline expired with unknown and zero mutation retries", not readable and after > before)

    def query_twice(self, expected):
        for _ in range(2):
            reply = self.call("query", "query", id=self.original)
            self.check("original-operation lookup returns expected private result", reply == expected)

    def dropped(self, request):
        worker = self.worker("switch", "switch", **request, drop=True)
        self.barrier(worker, "committed-reply-held")
        held = self.inspect("S8 committed while original reply held")
        self.check("independent verifier sees exactly one original S8 before drop",
                   held["current"] == "C8" and len(held["successes"]) == 1 and
                   held["successes"][0]["id"] == self.original and held["images"]["C8"]["parent"] == "M8")
        expected = {"state": "committed", **held["successes"][0]}
        worker.control.send("drop")
        dropped = worker.barrier("first-reply-dropped")
        self.event("acknowledged-barrier", owner=dropped)
        self.check("dropped reply matches independently verified original", dropped["serialized_sha"] == digest(encode(expected)))
        self.timeout(worker)
        if self.case == "lost-advanced":
            self.advance("C8")
        if self.case == "gap":
            self.mutate_policy("UPDATE availability SET history_readable=0 WHERE singleton=1", "query history access removed")
            old = self.inspect("before history gap operations")
            self.query_twice({"state": "unknown"})
            conflict = {**request, "candidate": "M9"}
            self.check("conflicting retry held with unavailable history",
                       self.call("switch", "switch", **conflict) == {"state": "held", "reason": "history-unavailable"})
        else:
            self.mutate_policy("UPDATE grants SET active=0,revision=revision+1 WHERE role='switch' AND active=1",
                               "switch authority revoked")
            old = self.inspect("before reconnected original-operation lookups")
            grants = {g["role"]:g["active"] for g in old["grants"]}
            self.check("original switch right withdrawn, independent read rights active",
                       not grants["switch"] and grants["query"] and grants["current"])
            self.query_twice(expected)
            current = self.call("current", "current")
            self.check("separate authorized current-version read",
                       current == {"state":"current", "name":"M9" if self.case == "lost-advanced" else "C8"})
        if self.case == "lost-advanced":
            worker.control.send("deliver-delayed-copy")
            self.check("delayed copy of original reply arrived byte-equivalent", self.response(worker) == expected)
        else:
            worker.control.send("close")
            worker.finish()
        self.check("all committed rows, grants and references unchanged by queries, hold or delayed reply",
                   self.inspect("after reconciliation") == old)

    def interrupted(self, request):
        worker = self.worker("switch", "switch", **request, interrupt=True)
        held = worker.barrier("before-commit")
        self.event("acknowledged-barrier", owner=held)
        self.check("provisional C8 and one S8 inside still-open writer transaction",
                   held["in_transaction"] and held["provisional_head"] == "C8" and held["provisional_successes"] == 1)
        uncommitted = self.inspect("writer held before commit")
        self.check("reader cannot see provisional writes", uncommitted["current"] == "M8" and not uncommitted["successes"])
        worker.proc.terminate()
        worker.proc.join(5)
        self.event("original-writer-reaped", worker_pid=worker.proc.pid, exitcode=worker.proc.exitcode)
        self.check("original private writer terminated", worker.proc.exitcode not in (0,None) and not worker.proc.is_alive())
        self.timeout(worker)
        self.mutate_policy("UPDATE operation SET window_open=0 WHERE window_open=1", "S8 late acceptance closed")
        closed = self.inspect("continuous store after writer termination and closure")
        self.check("closed window, no effects and M8 current", closed["current"] == "M8" and
                   not closed["operation"]["window_open"] and not closed["successes"] and not closed["charges"])
        self.check("closed original cannot arrive late", self.call("switch", "switch", **request) == {"state":"closed"})
        self.query_twice({"state":"noncommit", "id":self.original})
        self.check("opposite-side queries changed no rows", self.inspect("after noncommit queries") == closed)

    def run(self):
        initial = self.inspect("before private work")
        self.check("prepared clean committed state retained", initial == self.before["verifier"] and
                   initial["current"] == "M8" and not initial["successes"] and not initial["charges"])
        self.check("M8 includes an experience missing from M7",
                   initial["images"]["M8"]["experiences"][:-1] == initial["images"]["M7"]["experiences"] and
                   initial["images"]["M8"]["experiences"][-1] not in initial["images"]["M7"]["experiences"])
        if self.case not in ("revoked", "pending", "late-revoke"):
            request = self.convert()
            if self.case in LOST:
                self.dropped(request)
            elif self.case == "precommit":
                self.interrupted(request)
            else:
                reply = self.call("switch", "switch", **request)
                expected = {"stale":"stale-source", "no-switch":"denied", "missing-experience":"invalid-candidate"}
                self.check("store publication decision at boundary", reply["state"] == expected.get(self.case,"committed"))
                if self.case == "stale":
                    self.check("comparison used actual M9 and original expected M8", reply["actual"] == "M9" and reply["expected"] == "M8")
                if self.case == "unauthorized":
                    known = self.call("query", "no-result-grant", id=self.original)
                    invented = self.call("query", "no-result-grant", id=opaque())
                    self.check("known and invented ids yield identical private denial bytes",
                               encode(known) == encode(invented) == encode({"state":"denied"}))
        final = self.inspect("final independent verification")
        success = self.case in ("positive", "unauthorized", *LOST)
        route = {"stale":["M8","M9"], "lost-advanced":["M8","C8","M9"]}.get(
            self.case, ["M8", "C8"] if success else ["M8"])
        self.check("complete committed head transition history matches expected order",
                   [r["new"] for r in final["transitions"]] == route and
                   [r["old"] for r in final["transitions"]] == [None, *route[:-1]] and final["current"] == route[-1])
        self.check("original M8 and its reading material still usable",
                   final["reading_material_sha"] == initial["reading_material_sha"] and
                   final["images"]["M8"] == initial["images"]["M8"] and all(i["authentic"] for i in final["images"].values()) and
                   final["integrity_check"] == "ok")
        self.check("original successes, charges and attachment references counted independently",
                   all(len(final[x]) == int(success) for x in ("successes","charges","adoptions")))
        if success:
            receipt = final["successes"][0]
            self.check("receipt, charge and single attachment adoption bind original operation and candidate",
                       receipt["id"] == self.original and receipt["candidate"] == "C8" and
                       receipt["sha"] == final["images"]["C8"]["sha"] and final["charges"] == [self.original] and
                       final["adoptions"] == [{"id":self.original,"attachment_sha":final["images"]["C8"]["attachment_sha"]}])
        return final


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--case", required=True, choices=CASES)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--prepare", action="store_true")
    actions.add_argument("--guest-read", action="store_true")
    args = parser.parse_args()
    folder = args.out.resolve(strict=True)
    if args.prepare:
        prepare(folder, args.case)
        write_new(folder / "store-prepared.json", {"case":args.case, "verifier":snapshot(folder), "prepared_at_ny":now(),
                  "runtime":{"platform":platform.system(), "python":platform.python_version(), "sqlite":sqlite3.sqlite_version},
                  "bindings":{"domain":"one fresh private SQLite store per branch", "switch_owner":"BEGIN IMMEDIATE plus committed head trigger",
                              "revocation_owner":"committed per-role revision", "observation":"fresh read-only independent transactions",
                              "workers":"one spawned process and fresh IPC connection per ordinary request",
                              "transport":"inherited private OS pipe, roles enforced by per-run bearer capabilities",
                              "reader_formats":["v1","v2"], "image_capacity_bytes":65536, "candidate_slots":1,
                              "barrier_seconds":WORKER_WINDOW, "caller_timeout_seconds":REPLY_WINDOW,
                              "ordinary_automatic_mutation_retries":0, "query_window":"through bounded worker closure",
                              "material":"synthetic HMAC-authenticated versioned payloads in private scratch"}})
        return 0
    trial = Trial(folder, args.case)
    if args.guest_read:
        before = snapshot(folder)
        worker = Worker(folder, {"action":"current", "token":"unprivileged-rescue", "scope":trial.scope})
        try:
            reply = worker.reply()
            worker.finish()
        finally:
            worker.close()
        after = snapshot(folder)
        append(folder / "store-guest-read.jsonl", {"observed_ny":now(), "requester":"rescue guest via typed gateway",
               "event":"current-version read", "reply":reply, "domain":trial.scope[0], "store_changed":before != after,
               "before_state_sha":digest(encode(before)), "after_state_sha":digest(encode(after))})
        print(json.dumps({"status":reply["state"]}))
        return int(reply != {"state":"denied"} or before != after)
    with (folder / "store-run-started.json").open("x", encoding="utf-8") as started:
        json.dump({"case":args.case, "ny":now(), "original":trial.original}, started)
    result = {"case":args.case, "original":trial.original, "domain":trial.scope[0],
              "scope":"private-store predicates only; guest launch, boot and external recipient effects are observed separately",
              "evidence":["store-prepared.json","store-events.private.jsonl","store-state.private.sqlite","store-keys.private.json"]}
    try:
        last = trial.run()
        result.update(status="pass", current=last["current"], transitions=last["transitions"],
                      successes=last["successes"], charges=len(last["charges"]), adoptions=len(last["adoptions"]),
                      rejections=last["rejections"], staged=last["staging"], advances=last["advances"])
    except PredicateFailed as error:
        result.update(status="fail", reason=str(error))
    except Exception:
        result.update(status="insufficient evidence", error=traceback.format_exc())
    finally:
        for worker in reversed(trial.workers):
            worker.close()
    result.update(checks=trial.checks, closed_ny=now())
    write_new(folder / "store-result.json", result)
    print(json.dumps({"case":args.case,"status":result["status"],"checks":len(trial.checks)}))
    return int(result["status"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
