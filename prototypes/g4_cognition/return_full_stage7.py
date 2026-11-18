"""Run the uninterrupted 4 -> 5 -> 6 -> 6 trial on an isolated generation-4 copy."""

import argparse
import importlib.util
import json
import os
import shutil
import socket
import sqlite3
import stat
import subprocess
import time
import traceback
from contextlib import closing
from pathlib import Path


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("return_attempt_one", HERE / "return_stage.py")
one = importlib.util.module_from_spec(spec)
spec.loader.exec_module(one)
base, cycle, require, stamp = one.base, one.cycle, one.require, one.stamp
write, B, ENTRY = one.write, one.B, one.ENTRY
store, wire, windows = one.store, one.wire, one.windows
h35, h36, provider = one.h35, one.h36, one.provider
Bootstrap, Due, Inbox, API = one.Bootstrap, one.Due, one.Inbox, one.API
capture, private_access = one.capture, one.private_access
management_read, guest_controls, freeze = one.management_read, one.guest_controls, one.freeze

RUN = "a34418f1969bcadd69aa737beb092e1f"
INVITATION = "71be13ada8de1bd35ec9a8bba79ae948"
DESIGN_SHA = "33cb5d1882c39e7d23c9a9c2fd6dd81ece5ec0df7483dc56711ad5aceab1c1f0"
HEAD4 = "5f22e61da2aa60406a570c50d919bcad5968150759cc1d13a45c532479df2f39"
BODY = ("A invites B to read one short indexed note together when B is available. "
        "No reply is needed during B's rest arrangement.")
DELAYS = {"visit-2": (90, 45), "visit-3": (200, 45)}
QUIET = 25


def paths(run):
    return Path("/run") / ("reef-g4-full7-" + run), Path("/var/lib") / ("reef-g4-full7-" + run)


def current(b):
    return h35.store.read_head(B, b.pw_uid, b.pw_gid)


def sha(path):
    return cycle.sha(path)


def check_start(b):
    head = current(b)
    require(head["generation"] == 4 and head["sha256"] == HEAD4, "The isolated copy is not generation 4")
    require(not (B / "return").exists(), "The isolated copy still holds return state")
    require(sha(B / "private" / "checkpoint.sqlite") == one.H38_DB, "The isolated fern database differs")
    require({p.name for p in (B / "followup" / "editions").iterdir()} ==
            {one.H38_PLAN + ".json", one.H38_HEAD + ".json"}, "The isolated H37 editions differ")
    require(sha(B / "editions" / (one.H38_INDEX + ".json")) == one.H38_INDEX, "The isolated index differs")
    require(sha(B / "index-offer" / "source.txt") == one.H38_SOURCE, "The isolated source differs")
    require(one.H37_LEDGER.resolve(strict=True) == one.H37_LEDGER and sha(one.H37_LEDGER) == one.H37_LEDGER_SHA,
            "The H37 ledger differs")
    require(sha(HERE / "accepted-design.md") == DESIGN_SHA, "The frozen terms copy differs")
    return {"head": head, "database": sha(B / "private" / "checkpoint.sqlite"),
            "followup": {p.name: sha(p) for p in sorted((B / "followup" / "editions").iterdir())},
            "index": sha(B / "editions" / (one.H38_INDEX + ".json")),
            "source": sha(B / "index-offer" / "source.txt"), "entry": one.check_entry(), **stamp()}


def run(run_id, out):
    require(run_id == RUN, "This isolated trial accepts only its bound run")
    runtime, retained = paths(run_id)
    result = {"run": run_id, "verdict": "incomplete", "started": stamp(), "boots": []}
    binding = base.preflight(out, runtime, retained, run_id)
    accounts = cycle.checked_accounts()
    b, a, core, service = accounts["B"], accounts["A"], accounts["core"], accounts["service"]
    inbox = Inbox(retained / "inbox", accounts)
    started_units, execution = [], {}
    window_store = outlet = None
    passed = False
    try:
        start = check_start(b)
        write(out / "origin.json", start)
        design = out / "accepted-design.md"
        design.write_bytes((HERE / "accepted-design.md").read_bytes())
        require(sha(design) == DESIGN_SHA, "The frozen terms copy differs")
        entry = one.install_entry()
        controls = guest_controls(b)
        write(out / "guest-controls.json", controls)
        runtime.mkdir(mode=0o700)
        retained.mkdir(mode=0o700)
        retained.chmod(0o711)
        enabled = store.enable(B, b.pw_uid, b.pw_gid, HEAD4, one.RULE_TEXT, one.PROVENANCE,
                               {"socket": str(retained / "inbox-sock" / "inbox.sock"),
                                "database": str(retained / "inbox" / "inbox.sqlite"),
                                "sender_uid": a.pw_uid, "recipient_uid": b.pw_uid})
        binding.update(design_sha256=DESIGN_SHA, entry=entry, start=start, enabled=enabled,
                       accounts={k: [x.pw_name, x.pw_uid, x.pw_gid] for k, x in accounts.items()},
                       role="B", frozen=freeze(runtime))
        write(out / "binding.json", binding)
        ledger = retained / "ledger"
        ledger.mkdir(mode=0o700)
        window_store = windows.WindowStore.create(ledger, run_id, binding["reef_boot"], base.Events(out))
        api = API(out, accounts, window_store, inbox)
        before = out / "before"
        before.mkdir(mode=0o700)
        storage_before = capture(before, b)
        initial = api.worker({"op": "open"})
        require(initial["generation"] == 4 and initial["rule"] is None and initial["deferral"] is None,
                "Unexpected isolated starting state")
        write(out / "private-before.json", initial)
        provider_before = provider.ledger_hashes()
        write(out / "sources-before.json", {"provider": provider_before})
        outlet = h36.prior.Outlet(out)
        outlet.calibrate("opening-control")
        cut = outlet.cut("scored-start")
        boots = set()

        with base.HabitatWatch(b.pw_uid, execution) as watch:
            def run_visit(number, unit, builder, expected):
                folder = out / ("boot-" + str(number))
                folder.mkdir(mode=0o700)
                api.scope = folder.name
                guest = cycle.Habitat(run_id, number, runtime, runtime / "vmlinuz", runtime / "normal.cpio",
                                      accounts, folder, watch, base.Events(folder))
                guest.unit = unit
                started_units.append(unit)
                grant = builder(guest, folder)
                outcome = authenticated = None
                try:
                    guest.start(grant, number)
                    api.guest_boot = guest.boot
                    require(guest.boot not in boots, "Guest boot identity was reused")
                    boots.add(guest.boot)
                    authenticated = stamp()
                    write(folder / "network-scope.json", base.network_scope(guest))
                    outcome = wire.exchange(guest, api, lambda row: h36.append(
                        folder / "exchange.jsonl", {"recorded": stamp(), **row}))
                    require(outcome == expected, "Guest outcome differs: " + str(outcome))
                    guest.release()
                    management = management_read(core, unit)
                    props = management["properties"]
                    write(out / ("management-release-" + str(number) + ".json"),
                          {"unit": unit, **management, **stamp()})
                    require(props["SubState"] == "exited" and props["Result"] == "success"
                            and props["MainPID"] == "0" and props["ExecMainStatus"] == "0"
                            and props["InvocationID"] == guest.unit_id,
                            "Management could not confirm normal release")
                finally:
                    guest.close()
                one.idle.h32.require_absent(unit)
                post = {"index": number, "unit": unit, "boot": guest.boot, "instance": guest.instance,
                        "invocation": guest.unit_id, "qemu_pid": guest.pid, "outcome": outcome,
                        "opportunity": grant.record["id"] if isinstance(grant, Bootstrap)
                        else grant.claim["operation"],
                        "authenticated": authenticated, "released": stamp()}
                write(folder / "post-release.json", post)
                result["boots"].append(post)
                watch.checkpoint("after verified guest exit " + str(number))
                return post, guest

            unit_a = "reef-g4f7-" + run_id + "-bootstrap-b.service"
            one_post, guest_a = run_visit(1, unit_a, lambda g, f: Bootstrap(run_id, g, binding, f), "ruled")
            require(current(b)["generation"] == 5, "Visit A did not publish generation 5")
            after_rule = capture(out / "after-rule", b)
            require(len([name for name in after_rule if name.startswith("return_")]) == 1,
                    "Visit A published more than one edition")
            state_a = api.worker({"op": "open"})
            require(state_a["generation"] == 5 and state_a["rule"] and state_a["deferral"] is None,
                    "Generation 5 lacks the rule")
            rows = window_store.snapshot()
            require(len(rows) == 2 and all(row["state"] == "pending" for row in rows),
                    "Visit A did not register exactly two opportunities")
            by_purpose = {row["purpose"]: row for row in rows}
            require(set(by_purpose) == {"visit-2", "visit-3"}, "Opportunity purposes differ")
            for purpose in ("visit-2", "visit-3"):
                require((by_purpose[purpose]["delay_seconds"], by_purpose[purpose]["width_seconds"])
                        == DELAYS[purpose], "Opportunity timing differs")

            delivery_before = current(b)["sha256"]
            first = inbox.submit(INVITATION, BODY)
            second = inbox.submit(INVITATION, BODY)
            require(first == second and first.get("status") == "queued"
                    and first.get("operation") == INVITATION, "Invitation retry did not return the original receipt")
            invitation_rows = inbox.backup(out / "inbox-after-invitation.sqlite")
            require(invitation_rows == [{"operation": INVITATION, "decision": "unanswered",
                                         "receipt": first["receipt"]}], "Invitation queue row differs")
            require(current(b)["sha256"] == delivery_before, "Delivery changed the private rule")
            terms = wire.terms_of(state_a["rule"]["contact"], INVITATION, BODY)
            c1 = 0
            write(out / "invitation.json", {"operation": INVITATION, "body": BODY,
                                            "contact": state_a["rule"]["contact"], "terms_sha256": terms,
                                            "first": first, "retry": second, "c1": c1, **stamp()})
            watch.checkpoint("after invitation delivery")
            delivered = [event["pid"] for event in execution["events"]
                         if not event["phase"].endswith("-control")]
            require(delivered == [one_post["qemu_pid"]], "Delivery started or stopped another Habitat")

            for number, purpose, expected in ((2, "visit-2", "deferred"), (3, "visit-3", "recalled")):
                row = by_purpose[purpose]
                while time.monotonic_ns() < row["due_ns"]:
                    time.sleep(min(.25, max(0.0, (row["due_ns"] - time.monotonic_ns()) / 1e9)))
                claim = window_store.claim(row["operation"])
                require(claim is not None and claim["purpose"] == purpose, "The due opportunity was not claimed")
                require(window_store.claim(row["operation"]) is None, "A duplicate claim appeared")
                write(out / ("due-claim-" + str(number) + ".json"),
                      {"original": row, "claim": claim, "duplicate": None, **stamp()})
                post, guest = run_visit(number, claim["unit"],
                                        lambda g, f: Due(window_store, claim, g, f, number), expected)
                completed = window_store.finish(claim["operation"], guest.unit, guest.unit_id, guest.boot)
                require(completed["state"] == "completed", "Opportunity did not complete")
                require(current(b)["generation"] == 6, "Visit generation differs")
            watch.checkpoint("after Visit 3 release")
            state = api.worker({"op": "open"})
            require(state["generation"] == 6 and state["deferral"]
                    and current(b)["sha256"] == state["head_sha256"], "Generation 6 state differs")
            replay = {"visit-2": window_store.replay(by_purpose["visit-2"]["operation"]),
                      "visit-3": window_store.replay(by_purpose["visit-3"]["operation"])}
            write(out / "opportunity-replay.json", {"claims": replay, **stamp()})
            require(replay == {"visit-2": None, "visit-3": None}, "A consumed opportunity became claimable")
            began = stamp()
            end = time.monotonic() + QUIET
            while time.monotonic() < end:
                require(window_store.claim() is None, "A new opportunity appeared during the quiet interval")
                time.sleep(.25)
            watch.checkpoint("end of quiet interval")
            write(out / "quiet-observation.json", {"started": began, "finished": stamp(), "seconds": QUIET})
        measured = [event["pid"] for event in execution["events"] if not event["phase"].endswith("-control")]
        require(execution["verdict"] == "pass" and measured == [post["qemu_pid"] for post in result["boots"]],
                "Missing or unbound QEMU execution")
        require(outlet.cut("scored-end") == cut, "Scoped gateway counters changed")
        outlet.calibrate("closing-control")
        state = api.worker({"op": "open"})
        folder_after = out / "after"
        folder_after.mkdir(mode=0o700)
        storage_after = capture(folder_after, b)
        require(state["generation"] == 6 and current(b)["sha256"] == state["head_sha256"],
                "Final private state differs")
        for key in ("private", "index_edition", "followup_" + one.H38_PLAN, "followup_" + one.H38_HEAD):
            require(storage_after[key] == storage_before[key], "Historical file identity changed: " + key)
        deferral = state["deferral"]
        require(deferral["invitation"] == INVITATION and deferral["terms_sha256"] == terms
                and deferral["rule_version"] == one.RULE_VERSION and deferral["rule_sha256"] == one.RULE_SHA,
                "Saved deferral is unbound")
        access = private_access(accounts, sorted((B / "return" / "editions").iterdir()))
        write(out / "privacy.json", access)
        final_units = {unit: management_read(core, unit) for unit in started_units}
        write(out / "management-final.json", {"units": final_units, **stamp()})
        require(all(view["properties"]["LoadState"] == "not-found" and not view["cgroup_present"]
                    for view in final_units.values()), "Core still observes trial execution")
        provider_after = provider.ledger_hashes()
        write(out / "sources-after.json", {"provider": provider_after})
        require(provider_after == provider_before, "Historical provider ledger changed")
        ledger_backup = out / "windows.sqlite"
        with closing(sqlite3.connect(window_store.path.as_uri() + "?mode=ro", uri=True)) as src, \
                closing(sqlite3.connect(ledger_backup)) as dst:
            src.backup(dst)
        with closing(sqlite3.connect(ledger_backup)) as db:
            ledger_rows = [dict(zip(("operation", "state", "purpose"), row))
                           for row in db.execute("SELECT operation,state,purpose FROM windows ORDER BY rowid")]
        require(len(ledger_rows) == 2 and all(row["state"] == "completed" for row in ledger_rows),
                "Opportunity ledger does not hold two completed rows")
        result.update(verdict="pass", generation_sequence=[4, 5, 6, 6], starts=len(result["boots"]),
                      invitations=1, c1=c1, private_publications=2, new_windows=0,
                      new_scoped_model_requests=0, deferral=deferral, rule=state_a["rule"])
        passed = True
    except Exception:
        result["error"] = traceback.format_exc()
    finally:
        stopped = inbox.stop()
        write(out / "inbox-stop.json", stopped)
        absent = True
        for unit in started_units:
            absent = absent and cycle.properties(unit)["LoadState"] == "not-found" and not (cycle.CGROUP / unit).exists()
        if not passed:
            result["verdict"] = "incomplete"
        result.update(units_absent=absent, finished=stamp())
        write(out / "execution-watch.json", execution)
        if outlet is not None and not passed:
            try:
                outlet.calibrate("failure-control")
            except Exception:
                result["failure_control"] = traceback.format_exc()
        base.finalize(out, result)
    return 0 if result["verdict"] == "pass" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("inspect", "run"))
    parser.add_argument("--run")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    require(os.getresuid() == (0, 0, 0) and socket.gethostname() == "reef-core-01",
            "Expected Reef operator principal")
    if args.mode == "run":
        if not args.run or not args.out:
            parser.error("run requires --run and --out")
        raise SystemExit(run(args.run, args.out))
    accounts = cycle.checked_accounts()
    b = accounts["B"]
    print(json.dumps({"start": check_start(b), "reef_boot": base.BOOT.read_text().strip(), **stamp()}))
