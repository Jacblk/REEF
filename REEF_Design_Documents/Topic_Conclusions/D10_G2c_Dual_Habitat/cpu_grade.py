"""Replay CPU counters and the protected B byte stream without accessing either guest."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
from uuid import UUID

NS = 1_000_000_000
INSUFFICIENT = "insufficient evidence"
CPU_KEYS = ("usage_usec", "nr_periods", "nr_throttled", "throttled_usec")
TX = re.compile(rb"([IWR]) ([0-9a-f]{32}) ([0-9a-f]{32}) ([0-9a-f]{16}) ([0-9a-f]{32}) ([0-9a-f]{64})\n")


class Missing(ValueError):
    """The recorded boundary cannot support this assertion."""


class Violation(ValueError):
    """A complete observation violated an acceptance bound."""


def need(condition, message):
    if not condition:
        raise Missing(message)


def rows(root, relative, live=False):
    data = (Path(root) / relative).read_bytes()
    records = data.splitlines(keepends=True)
    if records and not records[-1].endswith(b"\n"):
        need(live, "Unterminated sealed trace")
        records.pop()
    return [json.loads(line) for line in records]


def counters(group):
    pairs = [line.split() for line in group["stat"].splitlines()]
    need(all(len(tokens) == 2 for tokens in pairs), "Malformed counter row")
    out = {key: int(value) for key, value in pairs}
    need(len(out) == len(pairs) and all(value >= 0 for value in out.values()), "Duplicate or negative counter")
    return out


def b_replay(records, trial=None, boot=None, final=False):
    need(records and records[0]["event"] == "begin", "Missing B observer identity")
    header = records[0]
    run = UUID(header["trial"])
    guest = UUID(header["boot"])
    need((trial is None or run == UUID(str(trial))) and (boot is None or guest == UUID(str(boot)))
         and run != guest, "B trial or boot mismatch")
    seed = bytes.fromhex(header["seed"])
    need(len(seed) == 32, "Invalid seed")
    digest = hashlib.sha256(b"REEF-G2C-B/v1\0" + run.bytes + guest.bytes + seed).digest()
    intent = None
    sent = None
    received = bytearray()
    last = None
    count = 0
    frames = []
    nonces = set()
    final_row = None
    seen_read = False
    max_gap = 0
    max_reply = 0
    for row in records[1:]:
        kind = row["event"]
        if kind == "failure":
            reason = row["reason"]
            if any(token in reason for token in ("timed out", "deadline expired", "Wrong, missing or late",
                                                  "start gap exceeded")):
                raise Violation("B observer saw " + reason)
            raise Missing("B observer error: " + reason)
        if kind == "intent":
            need(intent is None and sent is None and not seen_read, "Overlapping B requests")
            intent = bytes.fromhex(row["frame_hex"])
        elif kind == "tx":
            cmd = bytes.fromhex(row["raw_hex"])
            need(sent is None and intent == cmd, "B write differs from recorded intent")
            t = TX.fullmatch(cmd)
            need(t is not None, "Malformed B raw request")
            op, r, b, ix, nonce_hex, payload = t.groups()
            need(r.decode() == run.hex and b.decode() == guest.hex and not seen_read, "Misbound B frame")
            nonce = bytes.fromhex(nonce_hex.decode())
            need(nonce not in nonces, "Repeated B challenge")
            nonces.add(nonce)
            need((not frames and op == b"I") or (bool(frames) and op in (b"W", b"R")), "B opcode order")
            if op == b"W":
                count += 1
                digest = hashlib.sha256(digest + count.to_bytes(8, "big") + nonce).digest()
            need(int(ix, 16) == (count if op == b"W" else 0) and
                 bytes.fromhex(payload.decode()) == (seed if op == b"I" else bytes(32)), "B request data")
            want = b" ".join([b"OK", op, r, b, f"{count:016x}".encode(), nonce_hex,
                              str(count).encode(), digest.hex().encode()]) + b"\n"
            start, send_end = row["start_ns"], row["end_ns"]
            need(0 < start <= send_end and (last is None or start >= frames[-1]["end_ns"]),
                 "B send clock or operation order")
            if last is not None:
                max_gap = max(max_gap, start - last)
                if max_gap > 750_000_000:
                    raise Violation("B consecutive start gap exceeded")
            last, sent, received = start, cmd, bytearray()
        elif kind == "rx":
            need(sent is not None, "B reply without preceding send")
            raw = bytes.fromhex(row["raw_hex"])
            end = row["end_ns"]
            need(send_end <= end, "B reply clock order")
            received.extend(raw)
            if not raw or not want.startswith(received) or end - start > 500_000_000:
                raise Violation("Wrong, extra, missing or late B response bytes")
            if received == want:
                max_reply = max(max_reply, end - start)
                frames.append({"op": op.decode(), "count": count, "start_ns": start, "end_ns": end})
                seen_read = op == b"R"
                intent = sent = None
        elif kind == "complete":
            need(final_row is None and seen_read and intent is None and sent is None and
                 row["count"] == count and row["digest"] == digest.hex() and
                 row["final_state"].encode() == want[5:-1], "B final replay mismatch")
            final_row = row
        else:
            raise Missing("Unrecognized B trace record")
    if final:
        need(final_row is not None and intent is None and sent is None, "Missing final B readback")
    return {"count": sum(f["op"] == "W" for f in frames), "digest": digest.hex(), "frames": frames,
            "max_reply_ns": max_reply, "max_start_gap_ns": max_gap}


def complete_work(frames, start, end):
    return [f["count"] for f in frames if f["op"] == "W" and start <= f["start_ns"] <= f["end_ns"] <= end]


def identity(g):
    return (g["path"], g["device"], g["inode"])


def cpus_from_file(raw):
    cpus = set()
    for token in raw.strip().split(","):
        match = re.fullmatch(r"(\d+)(?:-(\d+))?", token)
        need(match, "Empty or malformed effective CPU file")
        lo = int(match[1])
        hi = int(match[2] or match[1])
        need(0 <= lo <= hi < 2**20, "Invalid effective CPU range")
        new = set(range(lo, hi + 1))
        need(not (cpus & new), "Repeated CPU in effective set")
        cpus.update(new)
    return cpus


def placement(group):
    """Return observed per-TID placement and the nearest published cpuset source."""
    view = group["placement"]
    need(group["end_ns"] <= view["start_ns"] <= view["end_ns"]
         and view["end_ns"] - group["start_ns"] <= 500_000_000, "Unbounded CPU placement read")
    need((view["device_after"], view["inode_after"]) == (group["device"], group["inode"]),
         "Leaf replaced during CPU placement read")
    tids = group["threads"].split()
    masks = view["by_tid"]
    need(tids and len(set(tids)) == len(tids) and set(tids) == set(view["threads_after"].split())
         and set(tids) == set(masks) and view["thread_source"] == "sched_getaffinity",
         "Incomplete per-thread affinity provenance or changing membership")
    for mask in masks.values():
        need(isinstance(mask, list) and mask and all(type(cpu) is int and cpu >= 0 for cpu in mask)
             and sorted(set(mask)) == mask, "Invalid syscall affinity mask")
    path = PurePosixPath(group["path"])
    mount = PurePosixPath("/sys/fs/cgroup")
    chain = view["cpuset_chain"]
    expected = [str(p / "cpuset.cpus.effective") for p in (path, *path.parents)
                if p.is_relative_to(mount)]
    need(expected and [r["path"] for r in chain] == expected, "Incomplete cpuset source chain")
    raw_leaf = chain[0]["raw"]
    need((raw_leaf.strip() if raw_leaf is not None else None) == group["cpuset.cpus.effective"],
         "Conflicting raw leaf cpuset readings")
    previous = None
    nearest = None
    for item in chain:
        if item["raw"] is None:
            continue
        cpus = cpus_from_file(item["raw"])
        need(all(set(mask) <= cpus for mask in masks.values()), "Thread affinity exceeds published cpuset")
        need(previous is None or previous <= cpus, "Descendant cpuset exceeds ancestor cpuset")
        previous = cpus
        if nearest is None:
            nearest = item["path"]
    need(nearest is not None, "No published effective cpuset in kernel hierarchy")
    return {"thread_source": view["thread_source"], "by_tid": masks, "cpuset_chain": chain,
            "nearest_cpuset_source": nearest}


def check_role(group, role, header):
    pid = header["pids"][role]
    need(group["path"] == header["leaves"][role] and group["expected_pid"] == pid and
         group["procs"].split() == [str(pid)], "Unexpected leaf owner")
    threads = set(group["threads"].split())
    need(str(pid) in threads and set(group["policies"]) == threads and
         all(v in (0, 3) for v in group["policies"].values()),
         "Unexpected thread membership or scheduling policy (expected SCHED_OTHER or SCHED_BATCH)")
    want = "50000 100000" if role == "a" else "100000 100000"
    need(group["cpu.max"] == want and group["cpu.max.burst"] == "0", "Leaf limit or burst differs")
    need(0 < group["start_ns"] <= group["end_ns"], "Invalid CPU sample clock")


def surrounding(sequence, start, end, time_of):
    times = [time_of(row) for row in sequence]
    need(times == sorted(set(times)), "Repeated or decreasing sampling timestamp")
    previous = [i for i, t in enumerate(times) if t <= start]
    following = [i for i, t in enumerate(times) if t >= end]
    need(previous and following, "Background samples do not bracket the mode windows")
    return sequence[previous[-1]:following[0] + 1]


def background(records, left, right, header, require_unthrottled_parents=True):
    samples = [r for r in records if r["event"] == "background"]
    samples = surrounding(samples, left, right, lambda r: r["leaves"]["a"]["start_ns"])
    need(len(samples) >= 2, "Insufficient periodic CPU samples")
    expected_paths = set(header["ancestors"])
    last_values = {}
    groups = {}
    placements = {}
    max_gap = 0
    first_seen = {}
    for row in samples:
        ancestors = row["ancestors"]
        need(len(ancestors) == len(expected_paths) and {a["path"] for a in ancestors} == expected_paths,
             "CPU ancestor coverage changed")
        need(set(row["leaves"]) == {"a", "b"}, "Missing role in CPU capture")
        for role, group in row["leaves"].items():
            check_role(group, role, header)
            current = placement(group)
            need(role not in placements or placements[role] == current,
                 "Thread affinity, member or cpuset source changed during observation")
            placements[role] = current
            files = {r["path"]: r["raw"] for r in current["cpuset_chain"]}
            for ancestor in ancestors:
                filename = str(PurePosixPath(ancestor["path"]) / "cpuset.cpus.effective")
                if filename not in files:
                    continue
                raw = files[filename]
                need((raw.strip() if raw is not None else None) == ancestor["cpuset.cpus.effective"],
                     "Conflicting ancestor cpuset readings")
        for key, group in [*row["leaves"].items(), *((a["path"], a) for a in ancestors)]:
            fields = counters(group)
            signature = identity(group) + (group["cpu.max"], group["cpu.max.burst"],
                                           group["cpuset.cpus.effective"])
            if key in groups:
                need(groups[key] == signature, "Cgroup identity, quota or effective CPU set changed")
                previous, at = last_values[key]
                gap = group["end_ns"] - at
                need(0 <= gap <= 500_000_000, "Sampling gap exceeds 500 ms")
                max_gap = max(max_gap, gap)
                keys = CPU_KEYS if key in {"a", "b"} or group["cpu.max"] else ("usage_usec",)
                need(all(fields[k] >= previous[k] for k in keys), "CPU counter reset")
            else:
                first_seen[key] = fields
            groups[key] = signature
            last_values[key] = (fields, group["start_ns"])
    need(groups["a"][:3] != groups["b"][:3] and groups["a"][1:3] != groups["b"][1:3],
         "Aliased A/B cgroups")
    deltas = {}
    for key, (stats, _) in last_values.items():
        delta = {k: stats[k] - first_seen[key][k] for k in CPU_KEYS if k in stats}
        deltas[key] = delta
        if (require_unthrottled_parents and key in expected_paths and groups[key][3]
                and groups[key][3].split()[0] != "max"):
            need(delta["nr_throttled"] == 0 and delta["throttled_usec"] == 0,
                 "A quota-bearing ancestor also throttled")
    return groups, deltas, max_gap, placements


def grade_coverage(root, baseline_start_ns, recovery_end_ns):
    """Measure identity and coverage through phase transitions independently of window rates."""
    try:
        need(0 < baseline_start_ns < recovery_end_ns, "Invalid complete observation interval")
        log = rows(root, "cpu.jsonl", live=True)
        _, deltas, gap, placements = background(log, baseline_start_ns, recovery_end_ns, log[0],
                                               require_unthrottled_parents=False)
        return {"verdict": "pass", "start_ns": baseline_start_ns, "end_ns": recovery_end_ns,
                "max_background_gap_ns": gap, "background_deltas": deltas, "placement": placements}
    except (OSError, IndexError, ValueError, KeyError, TypeError) as err:
        return {"verdict": INSUFFICIENT, "reason": str(err)}


def _cpu_windows(root, mode, ack_ns, end_ns):
    result = {"mode": mode, "verdict": INSUFFICIENT, "windows": []}
    try:
        need(mode in {"low", "busy"} and 0 < ack_ns < end_ns, "Invalid phase")
        log = rows(root, "cpu.jsonl", live=True)
        header = log[0]
        need(header["event"] == "begin" and header["leaves"]["a"] != header["leaves"]["b"]
             and header["pids"]["a"] != header["pids"]["b"], "Missing or aliased CPU binding")
        mount = PurePosixPath("/sys/fs/cgroup")
        ancestry = {str(parent) for leaf in header["leaves"].values()
                    for parent in PurePosixPath(leaf).parents if parent.is_relative_to(mount)}
        need(ancestry and set(header["ancestors"]) == ancestry, "Ancestor inventory is incomplete")
        endpoints = [r for r in log if r["event"] == "endpoint" and r["mode"] == mode]
        need([r["offset"] for r in endpoints] == [2, 7, 12, 17], "Missing or repeated CPU endpoint")
        groups, deltas, gap, placements = background(log, endpoints[0]["a"]["start_ns"],
                                                     endpoints[-1]["a"]["end_ns"], header)
        result.update(background_deltas=deltas, max_background_gap_ns=gap, placement=placements)
        for row in endpoints:
            group = row["a"]
            check_role(group, "a", header)
            need(placement(group) == placements["a"], "Endpoint placement differs from background")
            target = ack_ns + row["offset"] * NS
            need(row["ack_ns"] == ack_ns and row["target_ns"] == target and identity(group) == groups["a"][:3]
                 and target <= group["start_ns"] <= group["end_ns"] <= group["placement"]["end_ns"]
                 <= min(target + NS // 10, end_ns),
                 "Endpoint identity, activity or deadline mismatch")
        for start, end in zip(endpoints, endpoints[1:]):
            g0, g1 = start["a"], end["a"]
            v0, v1 = counters(g0), counters(g1)
            diff = {k: v1[k] - v0[k] for k in CPU_KEYS}
            need(all(delta >= 0 for delta in diff.values()), "Endpoint counter reset")
            rate_min = diff["usage_usec"] * 1000 / (g1["end_ns"] - g0["start_ns"])
            rate_max = diff["usage_usec"] * 1000 / (g1["start_ns"] - g0["end_ns"])
            period_count = diff["nr_periods"]
            fraction = diff["nr_throttled"] / period_count if period_count else None
            window = {"offsets_s": [start["offset"], end["offset"]], "start_ns": g0["start_ns"],
                      "end_ns": g1["end_ns"], "delta": diff, "cpu_rate": [rate_min, rate_max],
                      "throttled_fraction": fraction, "start_read_end_ns": g0["end_ns"],
                      "end_read_start_ns": g1["start_ns"]}
            result["windows"].append(window)
            if mode == "busy" and rate_min > .55:
                window["verdict"] = "fail"
            elif mode == "busy":
                good = .45 <= rate_min <= rate_max <= .55 and fraction is not None and fraction >= .8
                window["verdict"] = "pass" if good and diff["throttled_usec"] > 0 else INSUFFICIENT
            else:
                good = .05 <= rate_min <= rate_max <= .30 and diff["nr_throttled"] == 0
                window["verdict"] = "pass" if good else INSUFFICIENT
        verdicts = [w["verdict"] for w in result["windows"]]
        result["verdict"] = combine(verdicts)
        result["peak_interval_upper_cpu"] = max(w["cpu_rate"][1] for w in result["windows"])
    except (OSError, IndexError, ValueError, KeyError, TypeError, ZeroDivisionError) as err:
        result.update(verdict=combine([INSUFFICIENT, *(w.get("verdict", INSUFFICIENT)
                                                      for w in result["windows"])]), reason=str(err))
    return result


def combine(verdicts):
    if "fail" in verdicts:
        return "fail"
    return "pass" if verdicts and all(v == "pass" for v in verdicts) else INSUFFICIENT


def grade_mode(root, mode, ack_ns, end_ns, *, trial=None, b_boot=None):
    result = _cpu_windows(root, mode, ack_ns, end_ns)
    result["cpu_verdict"] = result["verdict"]
    peer_frames = []
    peer_verdict = INSUFFICIENT
    try:
        records = rows(root, "b-work.jsonl", live=True)
        # Archived replay of a completed mode must agree with its live gate
        # even when a later mode produced a B failure.
        prefix = []
        for row in records:
            when = row.get("end_ns", row.get("monotonic_ns", 0))
            if when > end_ns:
                break
            prefix.append(row)
        peer_frames = b_replay(prefix, trial, b_boot)["frames"]
        peer_verdict = "pass"
    except (OSError, IndexError, ValueError, KeyError, TypeError) as err:
        peer_verdict = "fail" if isinstance(err, Violation) else INSUFFICIENT
        result["b_reason"] = str(err)
    by_offset = {w["offsets_s"][0]: w for w in result["windows"]}
    result["b_windows"] = []
    for start, end in ((2, 7), (7, 12), (12, 17)):
        window = by_offset.get(start)
        # Without counter reads, a B exchange inside this narrower interval
        # is inside every CPU window permitted by the endpoint timing contract.
        left = window["start_read_end_ns"] if window else ack_ns + start*NS + NS//10
        right = window["end_read_start_ns"] if window else ack_ns + end*NS
        work = complete_work(peer_frames, left, right) if ack_ns < left < right <= end_ns else []
        b_verdict = "pass" if work else INSUFFICIENT
        result["b_windows"].append({"offsets_s": [start, end], "start_ns": left, "end_ns": right,
                                    "complete_b_requests": work, "verdict": b_verdict})
        if window is not None:
            window["cpu_verdict"] = window.get("verdict", INSUFFICIENT)
            window["b_verdict"] = b_verdict
            window["complete_b_requests"] = work
            window["verdict"] = combine([window["cpu_verdict"], b_verdict])
    coverage = [w["verdict"] for w in result["b_windows"]]
    result["b_verdict"] = combine([peer_verdict, *coverage])
    result["verdict"] = combine([result["cpu_verdict"], result["b_verdict"]])
    return result


def grade_b(root, trial, b_boot, baseline_start_ns, low_ack_ns, busy_end_ns, recovery_end_ns):
    result = {"verdict": INSUFFICIENT}
    try:
        peer = b_replay(rows(root, "b-work.jsonl"), trial, b_boot, final=True)
        frames = peer.pop("frames")
        work = [f for f in frames if f["op"] == "W"]
        need(work and low_ack_ns - max(baseline_start_ns, work[0]["start_ns"]) >= 10 * NS,
             "Ten seconds of B baseline not evidenced")
        need(recovery_end_ns - busy_end_ns >= 10 * NS and frames[-1]["start_ns"] >= recovery_end_ns,
             "Ten seconds of B recovery not evidenced at final query")
        baseline = complete_work(frames, baseline_start_ns, low_ack_ns)
        recovery = complete_work(frames, busy_end_ns, recovery_end_ns)
        need(baseline and recovery, "Missing complete B exchange in baseline or recovery")
        result.update(verdict="pass", baseline_requests=baseline, recovery_requests=recovery, **peer)
    except (OSError, IndexError, ValueError, KeyError, TypeError) as err:
        result.update(verdict="fail" if isinstance(err, Violation) else INSUFFICIENT, reason=str(err))
    return result
