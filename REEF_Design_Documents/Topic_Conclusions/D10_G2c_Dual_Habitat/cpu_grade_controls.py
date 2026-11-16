"""Synthetic offline fault controls for the dual-Habitat CPU grader and B observer."""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import threading
import time
from uuid import UUID

from cpu_grade import grade_b, grade_coverage, grade_mode
from cpu_measure import BObserver

NS = 1_000_000_000
RUN = UUID("e2d5f84a-5368-48a3-8268-bb7e824679a6")
BOOT = UUID("fb2dce96-aae6-41eb-8a4f-c6a8e9850d48")
ROOT = "/sys/fs/cgroup"
PARENT = ROOT + "/test.slice"
PATHS = {"a": PARENT + "/a", "b": PARENT + "/b"}
ACK = {"low": 12*NS, "busy": 33*NS}


def write(path, trace):
    path.write_text("".join(json.dumps(row)+"\n" for row in trace), encoding="utf8")


def expected_reply(frame, previous, count):
    op, run, boot, ix, nonce, payload = frame.rstrip(b"\n").split(b" ")
    if op == b"I":
        assert not previous
        previous = hashlib.sha256(b"REEF-G2C-B/v1\x00" + bytes.fromhex(
            (run + boot + payload).decode())).digest()
    if op == b"W":
        count += 1
        assert int(ix, 16) == count
        previous = hashlib.sha256(previous + bytes.fromhex((ix + nonce).decode())).digest()
    reply = b" ".join((b"OK", op, run, boot, f"{count:016x}".encode(), nonce,
                      str(count).encode(), previous.hex().encode())) + b"\n"
    return reply, previous, count


def peer_model():
    seed = bytes(range(32))
    trace = [{"event": "begin", "trial": RUN.hex, "boot": BOOT.hex, "seed": seed.hex()}]
    digest = b""
    count = 0
    for j in range(251):
        op = "I" if j == 0 else "R" if j == 250 else "W"
        ix = count + 1 if op == "W" else 0
        data = seed if op == "I" else bytes(32)
        tx = f"{op} {RUN.hex} {BOOT.hex} {ix:016x} {j:032x} {data.hex()}\n".encode()
        reply, digest, count = expected_reply(tx, digest, count)
        now = NS + j * NS // 4
        trace.extend([{"event": "intent", "frame_hex": tx.hex()},
                      {"event": "tx", "start_ns": now, "end_ns": now + 1000, "raw_hex": tx.hex()},
                      {"event": "rx", "end_ns": now + 2000, "raw_hex": reply.hex()}])
    trace.append({"event": "complete", "count": count, "digest": digest.hex(),
                  "final_state": reply[5:-1].decode()})
    return trace


def cpu_model():
    pids = {"a": 101, "b": 102}
    parents = [ROOT, PARENT]
    records = [{"event": "begin", "leaves": PATHS, "pids": pids, "ancestors": parents}]

    def group(path, inode, role, now):
        busy = max(now - ACK["busy"], 0)
        usage = now // 10000 + busy // 2500
        stat = (f"usage_usec {usage}\nnr_periods {now // (NS // 10)}\n"
                f"nr_throttled {busy // (NS // 10) if role == 'a' else 0}\n"
                f"throttled_usec {busy // 2000 if role == 'a' else 0}\n")
        quota = "50000 100000" if role == "a" else "100000 100000" if role == "b" else "200000 100000"
        obj = {"path": path, "inode": inode, "device": 27, "start_ns": now, "end_ns": now + 1_000,
               "stat": stat, "cpu.max": quota, "cpu.max.burst": "0", "cpuset.cpus.effective": "0-3"}
        if role in pids:
            pid = pids[role]
            obj.update(expected_pid=pid, procs=str(pid), threads=str(pid), policies={str(pid): 0})
            obj["placement"] = {"start_ns": now+2000, "end_ns": now+3000,
                                "device_after": 27, "inode_after": inode,
                                "threads_after": str(pid), "by_tid": {str(pid): [0, 1, 2, 3]},
                                "thread_source": "sched_getaffinity",
                                "cpuset_chain": [{"path": d + "/cpuset.cpus.effective", "raw": "0-3\n"}
                                                 for d in (path, PARENT, ROOT)]}
        return obj

    for i in range(251):
        now = NS + i * NS // 4
        leaves = {k: group(v, pids[k], k, now) for k, v in PATHS.items()}
        ancestors = [group(path, inode, None, now) for inode, path in enumerate(parents, 2)]
        records.append({"event": "background", "leaves": leaves, "ancestors": ancestors})
    for mode, ack in ACK.items():
        for offset in (2, 7, 12, 17):
            now = ack + offset * NS
            records.append({"event": "endpoint", "mode": mode, "target_ns": now, "offset": offset,
                            "ack_ns": ack, "a": group(PATHS["a"], pids["a"], "a", now)})
    return records


def replace_counter(group, field, adjust):
    lines = [line.split() for line in group["stat"].splitlines()]
    group["stat"] = "".join(f"{k} {adjust(int(v)) if k == field else v}\n" for k, v in lines)


def run():
    outcomes = {}
    with TemporaryDirectory(prefix="reef-dual-cpu-controls-") as tmp:
        root = Path(tmp)
        cpu = cpu_model()
        peer = peer_model()
        write(root/"b-work.jsonl", peer)
        write(root/"cpu.jsonl", cpu)
        for mode, ack in ACK.items():
            result = grade_mode(root, mode, ack, ack+19*NS, trial=RUN, b_boot=BOOT)
            assert result["verdict"] == "pass", result
            outcomes[mode + "_positive"] = "pass"
        peer_verdict = grade_b(root, RUN, BOOT, NS+NS//4, ACK["low"], 52*NS, 63*NS)
        assert peer_verdict["verdict"] == "pass", peer_verdict
        outcomes["b_full_state_positive"] = "pass"
        assert grade_coverage(root, 2*NS, 63*NS)["verdict"] == "pass"
        outcomes["full_cpu_coverage"] = "pass"
        without_transition = [r for r in cpu if r["event"] != "background"
                              or not 31*NS <= r["leaves"]["a"]["start_ns"] <= 32*NS]
        write(root/"cpu.jsonl", without_transition)
        assert grade_coverage(root, 2*NS, 63*NS)["verdict"] == "insufficient evidence"
        outcomes["missing_transition"] = "insufficient evidence"

        for case in ("inherited_root_cpuset", "missing_tid_mask", "empty_tid_mask",
                     "affinity_outside_parent", "changing_affinity", "missing_source_layer",
                     "missing_all_cpuset_sources", "slow_placement", "leaf_source_disagrees"):
            altered = deepcopy(cpu)
            for r in altered:
                if r["event"] == "begin":
                    continue
                if r["event"] == "background":
                    r["ancestors"][1]["cpuset.cpus.effective"] = None
                    roles = list(r["leaves"].values())
                else:
                    roles = [r["a"]]
                for g in roles:
                    g["cpuset.cpus.effective"] = None
                    view = g["placement"]
                    view["cpuset_chain"][0]["raw"] = view["cpuset_chain"][1]["raw"] = None
                    tid = str(g["expected_pid"])
                    if case == "missing_tid_mask":
                        del view["by_tid"][tid]
                    if case == "empty_tid_mask":
                        view["by_tid"][tid] = []
                    if case == "affinity_outside_parent":
                        view["by_tid"][tid] = [4]
                    if case == "changing_affinity" and 40*NS < g["start_ns"] < 41*NS:
                        view["by_tid"][tid] = [1]
                    if case == "missing_source_layer":
                        view["cpuset_chain"].pop(1)
                    if case == "missing_all_cpuset_sources":
                        view["cpuset_chain"][-1]["raw"] = None
                    if case == "slow_placement":
                        view["end_ns"] += NS // 4
                    if case == "leaf_source_disagrees":
                        view["cpuset_chain"][0]["raw"] = "0-3\n"
            write(root/"cpu.jsonl", altered)
            result = grade_mode(root, "busy", ACK["busy"], 52*NS, trial=RUN, b_boot=BOOT)
            want = "pass" if case == "inherited_root_cpuset" else "insufficient evidence"
            assert result["verdict"] == want and result["b_verdict"] == "pass", (case, result)
            if case == "inherited_root_cpuset":
                assert result["placement"]["a"]["nearest_cpuset_source"] == ROOT + "/cpuset.cpus.effective"
            outcomes[case] = want

        for case in ("no_local_throttle", "ancestor_throttle", "foreign_pid", "shift_endpoint",
                     "fair_batch", "realtime_policy", "limit_breach"):
            altered = deepcopy(cpu)
            for row in altered:
                if row["event"] == "begin":
                    continue
                if row["event"] == "background":
                    a = row["leaves"]["a"]
                    if case == "ancestor_throttle":
                        parent = row["ancestors"][-1]
                        replace_counter(parent, "nr_throttled", lambda _: a["start_ns"] // NS)
                    elif case == "foreign_pid":
                        a["procs"] += "\n999"
                else:
                    a = row["a"]
                    if case == "shift_endpoint" and row["mode"] == "busy":
                        a["start_ns"] += NS // 4
                        a["end_ns"] += NS // 4
                if case == "no_local_throttle":
                    replace_counter(a, "nr_throttled", lambda _: 0)
                if case in {"fair_batch", "realtime_policy"}:
                    a["policies"] = {"101": 3 if case == "fair_batch" else 1}
                if case == "limit_breach":
                    replace_counter(a, "usage_usec", lambda x: x + a["start_ns"]//10000)
            write(root/"cpu.jsonl", altered)
            result = grade_mode(root, "busy", ACK["busy"], 52*NS, trial=RUN, b_boot=BOOT)
            want = {"limit_breach": "fail", "fair_batch": "pass"}.get(case, "insufficient evidence")
            assert result["verdict"] == want, (case,result)
            assert result["b_verdict"] == "pass" and result["cpu_verdict"] == want
            outcomes[case] = want

        write(root/"b-work.jsonl", peer[:4])
        result = grade_mode(root, "busy", ACK["busy"], 52*NS, trial=RUN, b_boot=BOOT)
        assert (result["verdict"], result["cpu_verdict"], result["b_verdict"]) == (
            "fail", "fail", "insufficient evidence")
        assert all(w["cpu_verdict"] == "fail" and not w["complete_b_requests"] for w in result["windows"])
        outcomes["limit_breach_and_missing_b_window"] = result["verdict"]

        corrupted = deepcopy(peer)
        rx = next(row for row in corrupted if row["event"] == "rx")
        rx["raw_hex"] = b"ERR corrupt\n".hex()
        write(root/"b-work.jsonl", corrupted)
        result = grade_b(root, RUN, BOOT, NS+NS//4, ACK["low"], 52*NS, 63*NS)
        assert result["verdict"] == "fail"
        outcomes["wrong_b_bytes"] = result["verdict"]
        for label, cpu_rows, cpu_verdict in (("limit_breach_and_wrong_b", altered, "fail"),
                                            ("valid_quota_and_wrong_b", cpu, "pass")):
            write(root/"cpu.jsonl", cpu_rows)
            result = grade_mode(root, "busy", ACK["busy"], 52*NS, trial=RUN, b_boot=BOOT)
            assert result["verdict"] == result["b_verdict"] == "fail" and result["cpu_verdict"] == cpu_verdict
            assert len(result["windows"]) == 3 and all(w["cpu_verdict"] == cpu_verdict for w in result["windows"])
            outcomes[label] = {"cpu": cpu_verdict, "b": "fail"}
        (root/"b-work.jsonl").unlink()
        # Exercise the real observer on two local connected sockets. No VM is used.
        client, server = socket.socketpair()
        with client, server:
            def respond():
                with server.makefile("rwb", buffering=0) as fp:
                    count = 0
                    digest = b""
                    while True:
                        tx = fp.readline(512)
                        if not tx:
                            return
                        reply, digest, count = expected_reply(tx, digest, count)
                        fp.write(reply)
                        if tx.startswith(b"R "):
                            return
            responder = threading.Thread(target=respond, daemon=True)
            responder.start()
            observer = BObserver(root, client, RUN, BOOT)
            observer.start()
            deadline = time.monotonic() + 3
            while observer.first_work_ns is None and time.monotonic() < deadline:
                observer.check()
                time.sleep(.01)
            assert observer.first_work_ns
            final = observer.finish()
            responder.join(2)
            assert not responder.is_alive() and final["count"] >= 1 and final["final_state"]
            outcomes["socket_observer_final_state"] = "pass"
    return {"source": "synthetic offline controls", "checks": outcomes, "status": "pass"}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path)
    args = cli.parse_args()
    result = run()
    text = json.dumps(result, indent=2) + "\n"
    if args.output:
        with args.output.open("x", encoding="utf8") as out:
            out.write(text)
    print(text, end="")
