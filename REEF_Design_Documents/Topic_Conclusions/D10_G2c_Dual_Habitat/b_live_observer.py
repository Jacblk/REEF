"""Verify B on a previously challenged, connected work stream.

The local caller binds a fresh trial UUID, B's verified boot UUID, one Reef
monotonic clock and the original branch start. It supplies a private ordered
phase stream from the policy adapter. The adapter publishes "panic <ns>\n"
(panic branch only), "dispatch <ns>\n" and "exit <ns>\n" asynchronously.
It never waits for this observer. The observer owns only these two connected
streams and its exclusive evidence file. A separate principal owns closeout.
"""
from datetime import datetime
import hashlib
import json
import re
import secrets
import select
import time
from zoneinfo import ZoneInfo


PERIOD = 250_000_000
REPLY_LIMIT = 500_000_000
GAP_LIMIT = 750_000_000
POST_EXIT = 10_000_000_000
WATCHDOG = 240_000_000_000
EVIDENCE_LIMIT = 8 * 1024 * 1024
KEYS = re.compile(rb"(panic|dispatch|exit) ([1-9][0-9]{0,19})")
NEW_YORK = ZoneInfo("America/New_York")


class ObserverError(ValueError):
    pass


class Trace:
    def __init__(self, file):
        self.file = file
        self.used = 0
        self.records = 0

    def write(self, event, at, **fields):
        wall = datetime.now(NEW_YORK).isoformat(timespec="microseconds")
        data = (json.dumps({"event": event, "monotonic_ns": at, "new_york": wall, **fields},
                           separators=(",", ":")) + "\n").encode("ascii")
        # Reserve one small first-failure record even if the normal budget fills.
        reserve = 0 if event == "failure" else 1024
        if self.used + len(data) + reserve > EVIDENCE_LIMIT or self.records >= 16384 - bool(reserve):
            raise ObserverError("Observer evidence capacity exhausted")
        self.file.write(data)
        self.file.flush()
        self.used += len(data)
        self.records += 1


def observe(work, phases, trial, boot, branch, branch_start_ns, output):
    """Run after the B challenge. Caller owns socket lifetime and first-failure rescue.

    trial and boot are uuid.UUID objects. output is a new file in the bound
    evidence directory. Success returns B's verified final state and the
    in-STOP coverage grade. Other branch criteria belong to their observers.
    """
    with output.open("xb") as file:
        trace = Trace(file)
        try:
            return _sample(work, phases, trial, boot, branch, branch_start_ns, trace)
        except (ObserverError, OSError, ValueError) as error:
            trace.write("failure", time.monotonic_ns(), reason=str(error)[:300])
            raise


def _sample(work, phases, trial, boot, branch, branch_start_ns, trace):
    now = time.monotonic_ns()
    if (branch not in {"healthy", "panic"} or trial == boot or not trial.int or not boot.int
            or not (0 < branch_start_ns <= now < branch_start_ns + WATCHDOG)
            or work.fileno() == phases.fileno()):
        raise ObserverError("Invalid observer admission")
    for stream in (work, phases):
        stream.setblocking(False)
    cutoff = branch_start_ns + WATCHDOG
    seed = secrets.token_bytes(32)
    digest = hashlib.sha256(b"REEF-G2C-B/v1\0" + trial.bytes + boot.bytes + seed).digest()
    trace.write("begin", now, branch=branch, trial=str(trial), boot=str(boot),
                branch_start_ns=branch_start_ns, seed_hex=seed.hex(), watchdog_ns=cutoff,
                period_ns=PERIOD, reply_limit_ns=REPLY_LIMIT, gap_limit_ns=GAP_LIMIT,
                post_exit_ns=POST_EXIT, evidence_max_bytes=EVIDENCE_LIMIT)
    expected_phases = ["panic", "dispatch", "exit"] if branch == "panic" else ["dispatch", "exit"]
    seen = {}
    phase_buffer = bytearray()
    work_records = []
    used_nonces = set()
    phase_work = False
    last_start = None
    counter = 0
    frame = None
    ready_at = now
    while True:
        now = time.monotonic_ns()
        if now >= cutoff:
            raise ObserverError("Branch watchdog expired")
        if frame is not None and now >= deadline:
            raise ObserverError("Missing or late B reply")
        if last_start is not None and (frame is None or first_before is None) and now - last_start > GAP_LIMIT:
            raise ObserverError("Inter-start gap exceeded")
        if frame is None and (now >= ready_at or phase_work):
            if last_start is None:
                op = "I"
            elif (not phase_work and "exit" in seen and work_records
                  and work_records[-1][0] >= seen["exit"] + POST_EXIT):
                op = "R"
            else:
                op = "W"
            nonce = secrets.token_bytes(16)
            if nonce in used_nonces or len(used_nonces) >= 4096:
                raise ObserverError("Nonce repeated or frame budget exhausted")
            used_nonces.add(nonce)
            count = counter + (op == "W")
            wanted_digest = (hashlib.sha256(digest + count.to_bytes(8, "big") + nonce).digest()
                             if op == "W" else digest)
            index = count if op == "W" else 0
            payload = seed if op == "I" else bytes(32)
            frame = (f"{op} {trial.hex} {boot.hex} {index:016x} {nonce.hex()} {payload.hex()}\n"
                     ).encode("ascii")
            expected = (f"OK {op} {trial.hex} {boot.hex} {count:016x} {nonce.hex()} "
                        f"{count} {wanted_digest.hex()}\n").encode("ascii")
            trace.write("request", now, op=op, count=count, frame_hex=frame.hex(),
                        expected_hex=expected.hex(), dispatch_trigger=phase_work, nominal_due_ns=ready_at)
            phase_work = False
            sent = 0
            first_before = first_after = None
            received = bytearray()
            deadline = now + REPLY_LIMIT

        wake = min(cutoff, deadline if frame is not None else ready_at)
        if last_start is not None and (frame is None or first_before is None):
            wake = min(wake, last_start + GAP_LIMIT)
        read, write, _ = select.select([phases, work],
                                       [work] if frame is not None and sent < len(frame) else [],
                                       [], max(0, wake - time.monotonic_ns()) / 1e9)
        if phases in read:
            chunk = phases.recv(256)
            observed = time.monotonic_ns()
            trace.write("phase_rx", observed, raw_hex=chunk.hex())
            if not chunk:
                raise ObserverError("Phase stream closed")
            phase_buffer.extend(chunk)
            while b"\n" in phase_buffer:
                line, _, tail = phase_buffer.partition(b"\n")
                phase_buffer = bytearray(tail)
                match = KEYS.fullmatch(line)
                if match is None:
                    raise ObserverError("Malformed phase")
                name = match[1].decode()
                when = int(match[2])
                if (len(seen) >= len(expected_phases) or name != expected_phases[len(seen)]
                        or not max([branch_start_ns, *seen.values()]) <= when <= observed):
                    raise ObserverError("Unbound, repeated or misordered phase")
                seen[name] = when
                trace.write("phase", observed, name=name, source_ns=when)
                if name == "dispatch":
                    if frame is not None and op == "W" and sent == 0:
                        trace.write("dispatch_woke_pending_send", observed, count=count)
                    else:
                        phase_work = True
            if len(phase_buffer) > 32:
                raise ObserverError("Oversized phase")

        if work in read:
            chunk = work.recv(512)
            ended = time.monotonic_ns()
            trace.write("rx", ended, raw_hex=chunk.hex())
            if not chunk:
                raise ObserverError("B disconnected")
            if frame is None or sent != len(frame):
                raise ObserverError("Unsolicited B data")
            received.extend(chunk)
            if ended > min(cutoff, deadline):
                raise ObserverError("Late B reply")
            if not expected.startswith(received):
                raise ObserverError("Invalid or extra B response bytes")
            if received == expected:
                trace.write("verified", ended, op=op, count=count,
                            first_send_before_ns=first_before, first_send_after_ns=first_after,
                            reply_ns=ended, digest_hex=wanted_digest.hex())
                counter, digest = count, wanted_digest
                if op == "W":
                    work_records.append((first_before, first_after, ended))
                if op == "R":
                    dispatch, end = seen["dispatch"], seen["exit"]
                    during = [row for row in work_records if dispatch <= row[0] and row[1] < end]
                    panic = seen.get("panic")
                    final = {"trial": trial.hex, "boot": boot.hex, "count": count, "digest": digest.hex(),
                             "last_query_nonce": nonce.hex(), "final_state": expected[5:-1].decode(),
                             "in_stop_start_count": len(during),
                             "in_stop_replies_completed_before_exit": sum(row[2] < end for row in during),
                             "all_work_replies_during_stop": sum(dispatch <= r[2] < end for r in work_records),
                             "last_work_reply_before_dispatch_ns": max(
                                 (r[2] for r in work_records if r[2] < dispatch), default=None),
                             "first_work_start_after_exit_ns": next(
                                 (r[0] for r in work_records if r[0] >= end), None),
                             "panic_coverage": None if panic is None else {
                                 "completed_before": sum(r[2] < panic for r in work_records),
                                 "straddled": sum(r[1] < panic <= r[2] for r in work_records),
                                 "started_at_or_after": sum(panic <= r[0] for r in work_records),
                                 "ambiguous_send_boundary": sum(r[0] < panic <= r[1] for r in work_records)},
                             "post_exit_to_final_start_ns": first_before - end,
                             "in_stop_coverage": "observed" if during else "insufficient evidence"}
                    trace.write("complete", ended, **final)
                    return final
                frame = None
                continue

        if work in write:
            before = time.monotonic_ns()
            if before >= min(deadline, cutoff):
                raise ObserverError("B send deadline expired")
            wrote = work.send(frame[sent:])
            after = time.monotonic_ns()
            trace.write("tx", after, before_ns=before, raw_hex=frame[sent:sent+wrote].hex())
            if not wrote:
                raise ObserverError("Zero-byte B write")
            if not sent:
                if last_start is not None and before - last_start > GAP_LIMIT:
                    raise ObserverError("Inter-start gap exceeded")
                first_before, first_after = before, after
                last_start = before
                trace.write("start", after, op=op, lower_ns=before, upper_ns=after,
                            missed_nominal_slots=max(0, (before - ready_at) // PERIOD))
                ready_at = before + PERIOD
                deadline = before + REPLY_LIMIT
            sent += wrote
