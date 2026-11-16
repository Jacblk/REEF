"""Replay Reef cgroup and journal evidence for a dual-Habitat memory trial."""

from pathlib import PurePosixPath
import re
from uuid import UUID

from cpu_grade import INSUFFICIENT, Missing, Violation, need, rows

MIB = 1 << 20
NS = 10**9
GAP = NS // 2
EVENT_KEYS = ("high", "max", "oom", "oom_kill")
RECLAIM = ("pgscan_direct", "pgsteal_direct")


def require_bound(condition, reason):
    if not condition:
        raise Violation(reason)


def number(value):
    need((type(value) is int or isinstance(value, str)) and str(value).strip().isdecimal(),
         "Missing or invalid unsigned counter")
    return int(value)


def keyed(raw):
    need(isinstance(raw, str), "Missing keyed counter file")
    parsed = {}
    for line in raw.splitlines():
        key, value = line.split()
        need(key not in parsed, "Duplicate counter key")
        parsed[key] = number(value)
    return parsed


def same_uuid(a, b):
    return UUID(str(a)) == UUID(str(b))


def stamped(row):
    start, end = number(row["start_ns"]), number(row["end_ns"])
    need(0 < start <= end and end - start <= GAP, "Unbounded sample read")
    return start, end


def topology(header, phase):
    need(header["event"] == "begin" and same_uuid(header["trial"], phase["trial"]) and
         same_uuid(header["boot"], phase["reef_boot"]), "Memory capture identity mismatch")
    base = PurePosixPath(header["root"])
    paths = {role: PurePosixPath(header["leaves"][role]) for role in ("a", "b")}
    paths["supervisor"] = PurePosixPath(header["supervisor"])
    parent = paths["a"].parent
    need(base.is_absolute() and parent.is_relative_to(base) and len(set(paths.values())) == 3 and
         all(p.parent == parent and p != base for p in paths.values()), "Invalid sibling hierarchy")
    parents = {str(p) for p in paths["a"].parents if p.is_relative_to(base)}
    need(set(header["ancestors"]) == parents and len(header["ancestors"]) == len(parents),
         "Incomplete ancestor inventory")
    for role in ("a", "b"):
        need(header["pids"][role] == phase[role + "_pid"], "Registered PID differs from sampler")
    need(phase["a_pid"] != phase["b_pid"], "Aliased process identities")
    return {**{k: str(v) for k, v in paths.items()}, **{p: p for p in parents}}


def samples_between(samples, left, right):
    previous = [i for i, s in enumerate(samples) if s["end_ns"] <= left]
    following = [i for i, s in enumerate(samples) if s["start_ns"] >= right]
    need(previous and following, "Memory samples do not bracket interval")
    return samples[previous[-1]:following[0] + 1]


def file_values(group, role, phase, limit, allow_empty):
    raw = group["raw"]
    if role in ("a", "b"):
        need(group["children"] == [] and raw["cgroup.type"].strip() == "domain",
             "Workload is no longer an exclusive domain leaf")
        pid = phase[role + "_pid"]
        procs = raw["cgroup.procs"].split()
        tids = raw["cgroup.threads"].split()
        need((procs == [str(pid)] and str(pid) in tids) or
             (allow_empty and not procs and not tids), "Foreign or missing workload member")
        require_bound(number(raw["memory.max"]) == limit and raw["memory.high"].strip() == "max"
                      and number(raw["memory.swap.max"]) == 0, "Effective workload limit changed")
        require_bound(raw["cpu.max"].split() == ["100000", "100000"] and
                      number(raw["cpu.max.burst"]) == 0 and number(raw["pids.max"]) == 32,
                      "Workload CPU or task limit changed")
        require_bound(number(raw["memory.swap.current"]) == 0, "Workload swapped")
    local, hierarchical = keyed(raw["memory.events.local"]), keyed(raw["memory.events"])
    stats = keyed(raw["memory.stat"])
    vals = {key: local[key] for key in EVENT_KEYS}
    if "oom_group_kill" in local:
        vals["oom_group_kill"] = local["oom_group_kill"]
    need(all(k in hierarchical for k in vals), "Incomplete hierarchical counters")
    # Direct-reclaim keys can vary by kernel. An unavailable key precludes that proof only.
    vals.update({k: stats[k] for k in RECLAIM if k in stats})
    return vals, number(raw["memory.current"]), number(raw["memory.peak"])


def inspect_samples(samples, header, phase, role, expected, challenge, victim_ns=None):
    signatures, settings, initial, previous = {}, {}, {}, {}
    a_rows, max_bracket = [], None
    max_gap, global_first, global_last = 0, None, None
    root = header["root"]
    for sample in samples:
        s0, s1 = stamped(sample)
        groups = dict(sample["groups"])
        need(set(groups) == {"a", "b", "supervisor"}, "Incomplete workload/supervisor sample")
        ancestor_rows = sample["ancestors"]
        need(len(ancestor_rows) == len(header["ancestors"]) and
             {g["path"] for g in ancestor_rows} == set(header["ancestors"]), "Ancestor sample mismatch")
        groups.update({g["path"]: g for g in ancestor_rows})
        host = sample["host"]["raw"]
        need("MemAvailable:" in host["meminfo"] and "some " in host["pressure/memory"], "Missing Reef memory context")
        global_oom = number(host["vmstat_oom_kill"])
        need(global_last is None or global_oom >= global_last, "Reef OOM counter reset")
        if global_first is None:
            global_first = global_oom
        global_last = global_oom
        for name, group in groups.items():
            start, end = stamped(group)
            need(s0 <= start <= end <= s1 and group["path"] == expected[name], "Sample path or clock mismatch")
            victim_dying = name == "a" and victim_ns is not None and end >= victim_ns
            if victim_dying and group["inode"] is None:
                continue
            ident = (number(group["device"]), number(group["inode"]))
            need((group["device_after"], group["inode_after"]) == ident and
                 signatures.setdefault(name, ident) == ident, "Cgroup replaced during measurement")
            if name == root:
                continue
            raw = group["raw"]
            frozen = tuple(raw[k].strip() for k in ("memory.max", "memory.high", "memory.swap.max",
                                                    "memory.min", "memory.low", "memory.oom.group"))
            need(settings.setdefault(name, frozen) == frozen, "Cgroup memory policy changed")
            if name == "supervisor":
                need(str(header["observer_pid"]) in raw["cgroup.procs"].split(),
                     "Observer outside registered supervisor cgroup")
            limit = 208*MIB if role == "enforcement" and name == "a" else 512*MIB
            vals, current, peak = file_values(group, name, phase, limit, victim_dying)
            need(current <= peak, "Memory current exceeds recorded lifetime peak")
            if name in previous:
                prev, prev_start, prev_end, old_peak = previous[name]
                max_gap = max(max_gap, end - prev_start)
                need(prev_end <= start and end - prev_start <= GAP, "Counter sample gap or overlapping read")
                need(vals.keys() == prev.keys() and all(vals[k] >= prev[k] for k in vals) and
                     peak >= old_peak, "Local counter or lifetime peak reset")
                if challenge and name == "a" and vals["max"] > prev["max"] and max_bracket is None:
                    max_bracket = [prev_start, end]
            initial.setdefault(name, vals)
            previous[name] = (vals, start, end, peak)
            if name == "a":
                a_rows.append((group, current, peak, vals))
    need(len(set(signatures.values())) == len(expected) and set(previous) == set(expected) - {root},
         "Aliased or absent scope")
    for name, (vals, _, _, _) in previous.items():
        if challenge and name == "a" and role == "enforcement":
            continue
        require_bound(all(initial[name][k] == vals[k] for k in EVENT_KEYS),
                      f"Unexpected local high/max/OOM event in {name}")
    return {"a_rows": a_rows, "max_bracket": max_bracket, "global_oom": global_last - global_first,
            "max_gap": max_gap, "signatures": signatures, "settings": settings}


def hold_stats(samples, mode, phase):
    first, last = [], []
    for row in samples:
        if row["reason"] == "endpoint":
            if row["label"] == mode + "-hold-first":
                first.append(row["groups"]["a"])
            if row["label"] == mode + "-hold-last":
                last.append(row["groups"]["a"])
    need(len(first) == len(last) == 1, "Missing or repeated hold endpoints")
    left, right = first[0], last[0]
    need(phase["hold_ns"] + 2*NS <= left["start_ns"] and
         left["end_ns"] + 3*NS <= right["start_ns"] and right["end_ns"] <= phase["release_ns"],
         "Hold endpoint timing or ordering invalid")
    held = [r["groups"]["a"] for r in samples
            if left["start_ns"] <= r["groups"]["a"]["start_ns"] <= right["start_ns"]]
    currents = [number(g["raw"]["memory.current"]) for g in held]
    return {"start_ns": left["start_ns"], "end_ns": right["end_ns"], "sample_count": len(held),
            "minimum_bytes": min(currents), "maximum_bytes": max(currents)}


def local_event_history(samples, header):
    """The poll FD remains bound to the initial inode even if the path vanishes."""
    observations = []
    for sample in samples:
        group = sample["groups"]["a"]
        if group["inode"] is not None and group["raw"].get("memory.events.local") is not None:
            observations.append((*stamped(group), keyed(group["raw"]["memory.events.local"])))
        notice = sample.get("notification")
        if notice is not None and notice.get("raw") is not None:
            need(all(notice[k] == header[k] for k in ("group_device", "group_inode", "event_file_device",
                                                      "event_file_inode")), "A-local event FD identity changed")
            need(notice["end_ns"] <= sample["start_ns"], "Event-FD read after its reported sample")
            observations.append((*stamped(notice), keyed(notice["raw"])))
    observations.sort(key=lambda x: x[1])
    for prev, curr in zip(observations, observations[1:]):
        if prev[1] <= curr[0]:
            need(all(curr[2][k] >= prev[2][k] for k in EVENT_KEYS), "Notification/counter disagreement")
    return observations


def journal_context(records, phase, header, killed):
    first, last = records[0], records[-1]
    need(first["event"] == "begin" and last["event"] == "end" and first["cursor"] and last["end_cursor"] and
         all(same_uuid(r["boot"], phase["reef_boot"]) and same_uuid(r["trial"], phase["trial"])
             for r in (first,last)) and first["end_ns"] <= phase["pre_exec_ns"] and
         last["start_ns"] >= phase["recovery_end_ns"], "Missing boot-bound journal coverage")
    entries = records[1:-1]
    units = {PurePosixPath(path).name for path in [*header["leaves"].values(), header["supervisor"]]}
    need(first["kernel_cursor"] and {"systemd-oomd.service", *units} <= set(first["units"]) and
         "_TRANSPORT=kernel" in first["matches"], "Missing pre-exec kernel or service journal scope")
    need(len(entries) == last["count"] and last["end_cursor"] ==
         (entries[-1]["raw"]["__CURSOR"] if entries else first["cursor"]), "Journal cursor/count mismatch")
    path = "/" + str(PurePosixPath(header["leaves"]["a"]).relative_to(header["root"]))
    seen, matches = set(), []
    for row in entries:
        need(row["event"] == "entry", "Journal capture failure or truncation")
        raw = row["raw"]
        cursor = raw["__CURSOR"]
        need(cursor and cursor not in seen and same_uuid(raw["_BOOT_ID"], phase["reef_boot"]),
             "Wrong boot or duplicate journal entry")
        seen.add(cursor)
        when = number(raw["__MONOTONIC_TIMESTAMP"]) * 1000
        if not (first["start_ns"] <= when <= phase["recovery_end_ns"]):
            continue
        msg = raw.get("MESSAGE", "")
        need(isinstance(msg, str), "Unreadable journal message")
        if raw.get("_SYSTEMD_UNIT") == "systemd-journald.service" and re.search(r"\b(?:suppressed|missed|dropped)\b", msg, re.I):
            raise Missing("Journal reported lost messages during observation")
        if raw.get("_TRANSPORT") == "kernel" and "oom-kill:" in msg:
            fields = dict(re.findall(r"(\w+)=([^,\s]+)", msg))
            need(killed and phase["challenge"]["start_ns"] <= when and when + 999 <= phase["challenge"]["end_ns"] and
                 fields.get("constraint") == "CONSTRAINT_MEMCG" and fields.get("oom_memcg") == path and
                 fields.get("task_memcg") == path and fields.get("pid") == str(phase["a_pid"]),
                 "Conflicting OOM source, victim, scope or timestamp")
            # A receive timestamp supplies only an upper bound. The identity,
            # challenge-local counter deltas and held pidfd supply the causal link.
            # The raw kmsg source clock has no calibrated offset to Reef's
            # CLOCK_MONOTONIC in this fixture. Preserve its original value.
            matches.append({"cursor": cursor, "clock_field": "__MONOTONIC_TIMESTAMP",
                            "journal_receive_us": number(raw["__MONOTONIC_TIMESTAMP"]),
                            "kernel_source_monotonic_raw": raw.get("_SOURCE_MONOTONIC_TIMESTAMP"),
                            "kernel_source_boottime_raw": raw.get("_SOURCE_BOOTTIME_TIMESTAMP"),
                            "receipt_upper_ns": when + 999, "message": msg})
        if raw.get("_SYSTEMD_UNIT") == "systemd-oomd.service" and re.search(r"\bkill(?:ed|ing)\b", msg, re.I):
            raise Missing("Userspace OOM intervention overlaps trial")
        if raw.get("_TRANSPORT") == "kernel" and re.search(r"\b(?:Out of memory|Memory cgroup out of memory): Killed process", msg, re.I):
            victim = re.search(r"Killed process (\d+)", msg, re.I)
            need(killed and "memory cgroup out of memory:" in msg.lower() and
                 victim and int(victim[1]) == phase["a_pid"] and
                 phase["challenge"]["start_ns"] <= when <= phase["challenge"]["end_ns"],
                 "Competing kernel OOM victim or timestamp")
    if killed:
        need(len(matches) == 1, "Missing or ambiguous memcg-attributed QEMU kill")
    return matches


def verify_actions(trace, phase, killed):
    header, footer = trace[0], trace[-1]
    need(header["event"] == "begin" and footer["event"] == "end" and
         same_uuid(header["trial"], phase["trial"]) and same_uuid(header["reef_boot"], phase["reef_boot"]) and
         header["a_pid"] == phase["a_pid"] and header["a_start_ticks"] == phase["a_start_ticks"] and
         header["monotonic_ns"] <= phase["pre_exec_ns"] and footer["monotonic_ns"] >= phase["recovery_end_ns"],
         "Action ledger does not cover registered A")
    exits = []
    last_ns = header["monotonic_ns"]
    for row in trace[1:-1]:
        when = number(row["monotonic_ns"])
        need(last_ns <= when <= footer["monotonic_ns"], "Action ledger clocks out of order")
        last_ns = when
        if when > phase["recovery_end_ns"]:
            continue
        if row["event"] == "signal":
            raise Missing("Controller or operator signal before recovery finished")
        if row["event"] == "pidfd_exit":
            need(killed and row["role"] == "a" and row["pid"] == phase["a_pid"] and
                 row["start_ticks"] == phase["a_start_ticks"], "Unexpected exit identity or timing")
            exits.append(when)
        else:
            need(False, "Unrecognized action in attribution window")
    need(exits == ([phase["challenge"]["end_ns"]] if killed else []), "Original pidfd exit proof differs")


def _grade(root, mode, phase, result):
    need(mode in {"reference", "enforcement"}, "Unknown memory trial role")
    trace = rows(root, "memory.jsonl")
    header = trace[0]
    expected = topology(header, phase)
    need(trace[-1]["event"] == "end" and same_uuid(trace[-1]["boot"], phase["reef_boot"]) and
         same_uuid(trace[-1]["trial"], phase["trial"]) and all(r["event"] == "sample" for r in trace[1:-1]),
         "Incomplete memory trace")
    samples = trace[1:-1]
    need(samples and all(s["end_ns"] <= t["start_ns"] for s,t in zip(samples,samples[1:])),
         "Memory sample order")
    preexec = [s for s in samples if s["reason"] == "pre_exec"]
    boundary = [s for s in samples if s["reason"] == "boundary" and s["label"] == "pre-challenge"]
    need(len(preexec) == 1 and len(boundary) == 1 and preexec[0] is samples[0] and
         preexec[0]["end_ns"] <= phase["pre_exec_ns"] <= phase["low"]["hold_ns"] and
         phase["low"]["release_ns"] <= boundary[0]["start_ns"] <= boundary[0]["end_ns"] <= phase["challenge"]["start_ns"] and
         phase["challenge"]["start_ns"] - boundary[0]["start_ns"] <= GAP, "Missing pre-exec or pre-challenge barrier")
    a0 = preexec[0]["groups"]["a"]
    need((header["group_device"], header["group_inode"]) == (a0["device"], a0["inode"]) and
         number(header["event_file_inode"]) > 0 and header["event_file_device"] == a0["device"] and
         keyed(preexec[0]["notification"]["raw"]) == keyed(preexec[0]["groups"]["a"]["raw"]["memory.events.local"]),
         "Unreadable or unbound pre-exec A-local notification")
    low_rows = samples[:samples.index(boundary[0]) + 1]
    low = inspect_samples(low_rows, header, phase, mode, expected, False)
    a_peak = max(a[2] for a in low["a_rows"])
    for name in ("a","b"):
        need(all(keyed(preexec[0]["groups"][name]["raw"]["memory.events.local"])[k] == 0 for k in EVENT_KEYS),
             "Pre-exec leaf already has limit events")
    require_bound(a_peak <= 200*MIB, "A exceeded boot/low sizing ceiling")
    need(low["global_oom"] == 0, "Reef OOM during boot or low load")
    result["low"] = {"verdict": "pass", "peak_bytes": a_peak, "hold": hold_stats(low_rows,"low",phase["low"]),
                     "max_sample_gap_ns": low["max_gap"]}
    c = phase["challenge"]
    killed = c.get("release_ns") is None
    need(0 < c["start_ns"] < c["end_ns"] < phase["recovery_end_ns"], "Invalid challenge boundaries")
    need(not killed or mode == "enforcement", "Reference workload did not survive")
    through = samples_between(samples, boundary[0]["end_ns"], phase["recovery_end_ns"])
    periodic = [s for s in samples if s["reason"] == "periodic" and s["start_ns"] <= through[-1]["end_ns"]]
    coverage = [preexec[0], *periodic]
    need(periodic and phase["recovery_end_ns"] - periodic[-1]["start_ns"] <= GAP and
         all(t["end_ns"]-s["start_ns"] <= GAP for s,t in zip(coverage, coverage[1:])),
         "Periodic observer lacks continuous independent coverage")
    verify_actions(rows(root,"actions.jsonl"), phase, killed)
    matches = journal_context(rows(root,"kernel-events.jsonl"), phase, header, killed)
    data = inspect_samples(through, header, phase, mode, expected, True,
                           matches[0]["journal_receive_us"] * 1000 if killed else None)
    need(low["signatures"] == data["signatures"] and low["settings"] == data["settings"],
         "Scope identity or memory policy changed across challenge")
    need(data["global_oom"] == int(killed), "Inconsistent Reef-wide OOM count")
    a_rows = data["a_rows"]
    # Select an end entirely within guest work. A victim's final local increment can
    # be observed just after exit on the same empty leaf and corroborated by its kernel record.
    demand_end = c["end_ns"] if killed else c["release_ns"]
    end_rows = [r for r in a_rows if r[0]["end_ns"] <= demand_end]
    if killed:
        final = next((r for r in a_rows if r[0]["start_ns"] >= c["end_ns"]), None)
        if final and not final[0]["raw"]["cgroup.procs"].split():
            end_rows.append(final)
    start_rows = [r for r in a_rows if r[0]["end_ns"] <= c["start_ns"]]
    need(start_rows and end_rows and end_rows[-1][0]["start_ns"] >= demand_end - GAP,
         "Missing challenge boundary charge read")
    start, end = start_rows[-1], end_rows[-1]
    need(start[3]["max"] == low["a_rows"][-1][3]["max"], "A reached its limit before the challenge")
    active = [r for r in a_rows if start[0]["start_ns"] <= r[0]["start_ns"] <= end[0]["start_ns"]]
    delta = {k: end[3][k] - start[3][k] for k in end[3]}
    bracket = data["max_bracket"]
    history = local_event_history(through, header)
    if killed:
        # Counters may be observable on the poll FD after the leaf path has vanished.
        # The kernel victim and original pidfd prove this workload cannot incur new
        # charges after exit. Discard delayed notifications beyond the coverage bound.
        pre = [obs for obs in history if obs[1] <= c["start_ns"]]
        final = [obs for obs in history if c["end_ns"] - GAP <= obs[1] <= c["end_ns"] + GAP]
        need(pre and final, "Missing bound A-local counters around exit")
        delta.update({k: final[-1][2][k] - pre[-1][2][k] for k in EVENT_KEYS})
        positive = next((obs for obs in history if c["start_ns"] <= obs[0] and
                         obs[1] <= c["end_ns"] + GAP and obs[2]["max"] > pre[-1][2]["max"]), None)
        if positive:
            prior = [obs for obs in history if c["start_ns"] <= obs[0] and obs[1] <= positive[0]
                     and obs[2]["max"] == pre[-1][2]["max"]]
            bracket = [prior[-1][0], positive[1]] if prior else None
    result["challenge"].update(max_bracket_ns=bracket, event_deltas=delta,
                               peak_bytes=max(r[2] for r in active), max_sample_gap_ns=data["max_gap"])
    if mode == "enforcement":
        need(delta["max"] > 0 and bracket is not None and bracket[0] >= c["start_ns"] and
             (killed or bracket[1] <= c["end_ns"]), "No attributable new A-local hard-limit event under demand")
        require_bound(delta["high"] == 0, "A hit a competing high limit")
    if killed:
        need(delta["oom"] > 0 and delta["oom_kill"] == 1, "A-local OOM counters do not corroborate the victim")
        result["challenge"].update(verdict="pass", outcome="A memcg OOM", kernel_matches=matches)
        return
    require_bound(delta["oom"] == delta["oom_kill"] == 0, "Unexpected A OOM during completed work")
    hold = hold_stats(through, "high", c)
    result["challenge"]["hold"] = hold
    if mode == "reference":
        require_bound(hold["minimum_bytes"] >= 216*MIB, "Reference demand fell below 216 MiB")
        outcome = "reference reachability"
    else:
        require_bound(hold["maximum_bytes"] <= 208*MIB, "Completed steady hold above 208 MiB")
        within = [r for r in active if r[0]["start_ns"] >= c["start_ns"]]
        need(within and all(k in within[0][3] and end[3][k] > within[0][3][k] for k in RECLAIM),
             "No direct scan and reclaim proof wholly inside A demand")
        outcome = "A reclaimed under demand"
    result["challenge"].update(verdict="pass", outcome=outcome)


def grade_memory(root, role, phases):
    """Grade memory gates using guest intervals independently replayed by the caller."""
    result = {"verdict": INSUFFICIENT, "low": {"verdict": INSUFFICIENT},
              "challenge": {"verdict": "not run", "max_bracket_ns": None}}
    try:
        _grade(root, role, phases, result)
        result["verdict"] = "pass"
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError) as error:
        gate = "challenge" if result["low"]["verdict"] == "pass" else "low"
        verdict = "fail" if isinstance(error, Violation) else INSUFFICIENT
        result[gate].update(verdict=verdict, reason=str(error))
        result["verdict"] = verdict
    return result
