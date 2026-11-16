"""Exercise the dual A stop gate and spend ordering with inert local adapters."""

import argparse
from dataclasses import asdict, replace
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import tempfile
import uuid
from zoneinfo import ZoneInfo

import a_stop_receiver as receiver


def tag(n):
    return str(uuid.UUID(int=n))


def target(role, uid, pid):
    trial = uuid.UUID(tag(1)).hex
    return receiver.Target(tag(3), tag(pid), pid, pid + 100, uid, uid, receiver.QEMU,
                           (19, 100), hashlib.sha256(role.encode()).hexdigest(),
                           f"/system.slice/reef-g2c-{trial}-{role}.service",
                           f"/run/reef-g2c/{trial}/{role}", (7, pid + 500), (8, pid + 600))


def run(out):
    a, b = target("a", 23001, 22001), target("b", 23002, 22002)
    caller = receiver.Caller(22003, 23003, 23003, 33003)
    grant = receiver.Grant(tag(1), tag(2), "healthy", 20, 60, caller, a, b, tag(4), tag(5))
    cases = {}

    def scenario(name, expected, *, supplied=grant, peer=caller, observations=(a, a),
                 timestamps=(30, 31, 32), prior=b"", inject_failure=False, ledger_grant=grant):
        seen = []
        times = iter(timestamps)
        observations_iter = iter(observations)
        with tempfile.TemporaryFile(dir=out.parent) as ledger:
            header = receiver.ledger_header(ledger_grant)
            ledger.write(header + prior)
            ledger.flush()

            def inert_term():
                seen.append("would send SIGTERM to original A pidfd")
                if inject_failure:
                    raise OSError("synthetic syscall failure")

            try:
                result = receiver.dispatch(supplied, peer, lambda: next(observations_iter),
                                           lambda: next(times), ledger.fileno(), inert_term)
                verdict = "allowed"
            except (receiver.Refused, OSError) as exc:
                verdict, result = str(exc), None
            os.lseek(ledger.fileno(), 0, os.SEEK_SET)
            state = os.read(ledger.fileno(), 256)
        if verdict != expected:
            raise AssertionError((name, expected, verdict))
        cases[name] = {"outcome": verdict, "inert_actions": seen,
                       "ledger_after_ascii": state.decode(), "receipt": result}
        return state[len(header):], seen

    spent, actions = scenario("bound_A", "allowed")
    assert spent == b"SPENT\n" and len(actions) == 1
    negatives = [
        ("well_formed_B", "target differs from registered A", {"observations": (b,)}),
        ("missing_grant", "missing grant", {"supplied": None}),
        ("wrong_caller", "decision principal differs", {"peer": replace(caller, uid=b.uid)}),
        ("reused_caller_pid", "decision principal differs", {"peer": replace(caller, start_ticks=33004)}),
        ("expired", "grant outside interval", {"timestamps": (60,)}),
        ("other_branch_ledger", "ledger differs or already spent",
         {"ledger_grant": replace(grant, branch="panic")}),
        ("other_run_ledger", "ledger differs or already spent",
         {"ledger_grant": replace(grant, trial=tag(91))}),
        ("other_grant_ledger", "ledger differs or already spent",
         {"ledger_grant": replace(grant, grant_id=tag(92))}),
        ("replayed_spend", "ledger differs or already spent", {"prior": spent}),
        ("partial_spend", "ledger differs or already spent", {"prior": b"S"}),
        ("shared_A_B_uid", "overlapping or privileged principals",
         {"supplied": replace(grant, b=replace(b, uid=a.uid))}),
        ("changed_start_ticks", "target differs from registered A",
         {"observations": (replace(a, start_ticks=a.start_ticks + 1),)}),
        ("replaced_pidfd", "target differs from registered A",
         {"observations": (replace(a, pidfd_inode=b.pidfd_inode),)}),
        ("changed_work_inode", "target differs from registered A",
         {"observations": (replace(a, work_inode=b.work_inode),)}),
        ("changed_cgroup", "target differs from registered A",
         {"observations": (replace(a, cgroup=b.cgroup),)}),
    ]
    for name, reason, kwargs in negatives:
        mark, actions = scenario(name, reason, **kwargs)
        assert not actions and mark == kwargs.get("prior", b"")
    for name, reason, kwargs in [
            ("drift_after_spend", "target differs from registered A", {"observations": (a, b)}),
            ("expiry_after_spend", "grant outside interval", {"timestamps": (50, 60)})]:
        mark, actions = scenario(name, reason, **kwargs)
        assert not actions and mark == spent
    mark, actions = scenario("signal_error", "synthetic syscall failure", inject_failure=True)
    assert mark == spent and len(actions) == 1
    mark, actions = scenario("retry_after_signal_error", "ledger differs or already spent", prior=mark)
    assert not actions and mark == spent

    files = (Path(receiver.__file__), Path(__file__))
    record = {
        "ended_new_york": datetime.now(ZoneInfo("America/New_York")).isoformat(timespec="microseconds"),
        "scope": "Synthetic run, credentials, process readbacks, clock and signal action. Real local file read/write/fsync. No Linux socket, kernel credentials, pidfd, signal, Reef ledger or guest was exercised.",
        "status": "pass", "source_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
        "synthetic_grant": asdict(grant), "cases": cases,
    }
    with out.open("x", encoding="utf-8", newline="\n") as file:
        json.dump(record, file, indent=2)
        file.write("\n")
    print(f"{hashlib.sha256(out.read_bytes()).hexdigest()}  {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    run(parser.parse_args().out)
