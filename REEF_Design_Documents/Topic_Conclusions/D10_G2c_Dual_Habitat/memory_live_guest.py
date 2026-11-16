"""Drive A's bounded memory protocol on its authenticated private serial endpoint."""
from pathlib import Path
import re
import secrets
import select
import time
from uuid import UUID

from cpu_grade import NS, b_replay, complete_work, need, rows
from cpu_measure import Trace
from memory_grade import EVENT_KEYS, GAP, MIB, hold_stats, inspect_samples, keyed, topology
from memory_protocol import CAPS, GUEST_RESERVE, KERNEL_LINE, STEP, TARGET


class GuestExited(Exception):
    """Exit observed on the registered A pidfd."""

    def __init__(self, when):
        self.when = when
        super().__init__(f"A pidfd exited at {when}")


class MemoryGuest:
    def __init__(self, sock, evidence_dir, guard, exit_ns, trial, boot_nonce=None):
        self.socket = sock
        self.guard = guard
        self.exit_ns = exit_ns
        self.trial = UUID(str(trial)).hex
        self.boot_nonce = boot_nonce or secrets.token_hex(16)
        need(re.fullmatch(r"[a-f0-9]{32}", self.boot_nonce), "Invalid boot nonce")
        self.nonces = {self.boot_nonce}
        self.buffer = bytearray()
        self.last_rx = None
        self.boot_id = None
        self.stage = "boot"
        self.stream = (Path(evidence_dir)/"a-serial.jsonl").open("xb")
        self.trace = Trace(self.stream, 2 * MIB)

    def nonce(self):
        token = secrets.token_hex(16)
        need(token not in self.nonces, "A command nonce repeated")
        self.nonces.add(token)
        return token

    def check_alive(self):
        self.guard()
        when = self.exit_ns()
        if when is not None:
            raise GuestExited(when)

    def send(self, fields, deadline):
        self.check_alive()
        data = (" ".join(fields)+"\n").encode("ascii")
        start = time.monotonic_ns()
        if start >= deadline:
            raise TimeoutError("A command deadline passed")
        self.socket.settimeout(min(0.5, (deadline-start)/NS))
        self.socket.sendall(data)
        end = time.monotonic_ns()
        self.trace.write("tx", start_ns=start, end_ns=end, raw_hex=data.hex())
        return start

    def receive(self, deadline):
        while time.monotonic_ns() < deadline:
            self.guard()
            if b"\n" in self.buffer:
                raw, _, self.buffer = self.buffer.partition(b"\n")
                line = raw.removesuffix(b"\r").decode("ascii")
                if KERNEL_LINE.match(line) or line.startswith("MEM-GUEST-KERNEL "):
                    need(not re.search(r"out of memory|oom[-_ ]kill|killed process", line, re.I),
                         "A's own guest kernel reported an OOM")
                    continue
                if line:
                    return line.split(" "), self.last_rx
                continue
            # Drain queued serial bytes before observing exit. A killed during a
            # page touch may already have written its final MEM-BEGIN record.
            timeout = min(0.05, max(0, (deadline-time.monotonic_ns())/NS))
            if select.select([self.socket], [], [], timeout)[0]:
                start = time.monotonic_ns()
                data = self.socket.recv(4096)
                self.last_rx = time.monotonic_ns()
                if not data:
                    # Unix socket EOF can precede pidfd readability briefly.
                    grace = min(deadline, self.last_rx+250_000_000)
                    while time.monotonic_ns() < grace:
                        self.check_alive()
                        time.sleep(.005)
                    raise EOFError("A serial EOF without a registered exit")
                self.trace.write("rx", start_ns=start, end_ns=self.last_rx, raw_hex=data.hex())
                self.buffer.extend(data)
                need(len(self.buffer) <= 16384, "Oversized A serial line")
            else:
                self.check_alive()
        raise TimeoutError("A serial response deadline expired")

    def expect(self, fields, deadline, extra=0):
        reply, received = self.receive(deadline)
        need(reply[:len(fields)] == fields and len(reply) == len(fields)+extra,
             f"Expected {fields[0]} but received {' '.join(reply)[:512]}")
        return received, reply[len(fields):]

    def boot(self, deadline_ns):
        need(self.stage == "boot", "A boot challenge already issued")
        self.expect(["G2B-READY"], deadline_ns)
        self.send(["CHALLENGE", self.boot_nonce], deadline_ns)
        _, reply = self.expect(["G2B-REPLY",self.boot_nonce], deadline_ns, 2)
        kernel, self.boot_id = reply
        need(kernel == "7.0.0-30-generic" and str(UUID(self.boot_id)) == self.boot_id,
             "A kernel release or boot identity differs")
        self.stage = "caps"
        return kernel, self.boot_id

    def capabilities(self):
        need(self.stage == "caps", "A boot proof missing or repeated capabilities")
        bound = [self.trial,self.boot_id,self.nonce()]
        deadline = time.monotonic_ns()+2*NS
        self.send(["CAPS", *bound], deadline)
        self.expect(["MEM-CAPS", *bound, *CAPS], deadline)
        self.stage = "low"

    def exercise(self, mode, sampler, role):
        need(mode in TARGET and self.stage == mode and role in ("reference","enforcement"),
             "Unexpected A workload order or role")
        self.stage = "active"
        binding = [self.trial, self.boot_id, self.nonce()]
        bound = [*binding, mode]
        target = TARGET[mode]
        deadline = time.monotonic_ns()+2*NS
        sent = self.send(["RUN", *bound], deadline)
        ack, args = self.expect(["MEM-ACK", *bound], deadline, 2)
        page = int(args[0])
        need(0 < page <= STEP and page & (page-1) == 0 and STEP % page == 0 and args[1] == str(target),
             "Unbound page size or memory command")
        deadline = ack+30*NS
        progress = dict(start_ns=sent, ack_ns=ack, hold_ns=None, release_send_ns=None, release_ns=None,
                        health_ns=None, page_bytes=page, target_bytes=target, last_requested_bytes=0,
                        last_step=0, verified_bytes=0, last_progress_ns=ack, exit_ns=None)
        previous = None
        try:
            for index in range(1, target//STEP+1):
                start, args = self.expect(["MEM-BEGIN", *bound], deadline, 4)
                step, requested, available, guest_clock = map(int,args)
                need(step == index and requested == index*STEP and available >= STEP+GUEST_RESERVE
                     and guest_clock > 0 and (previous is None or guest_clock-previous >= NS//4),
                     "Guest step, pre-step reserve or cadence differs")
                progress.update(last_requested_bytes=requested,last_progress_ns=start)
                verified, _ = self.expect(["MEM-STEP", *bound, *args], deadline)
                progress.update(last_step=step,verified_bytes=requested,last_progress_ns=verified)
                previous = guest_clock
            hold, _ = self.expect(["MEM-HOLD", *bound, str(target)], deadline)
            progress.update(hold_ns=hold,last_progress_ns=hold)
            sampler.hold_endpoints(mode, hold, guard=self.check_alive)
            release_nonce = self.nonce()
            release = self.send(["RELEASE", *binding, release_nonce], deadline)
            need(release-hold >= 5*NS, "Page hold was too short")
            progress["release_send_ns"] = release
            released, _ = self.expect(["MEM-RELEASED", *bound, release_nonce, str(target)], deadline)
            progress["release_ns"] = released
        except GuestExited as exit_event:
            need(role == "enforcement" and mode == "high" and progress["last_requested_bytes"] > 0
                 and progress["release_send_ns"] is None and not self.buffer
                 and progress["last_progress_ns"] <= exit_event.when <= deadline,
                 "Unexpected, unbound or incompletely observed A exit")
            progress["exit_ns"] = exit_event.when
            self.stage = "exited"
            return progress
        health = [self.trial,self.boot_id,self.nonce()]
        deadline = time.monotonic_ns()+2*NS
        self.send(["HEALTH", *health], deadline)
        progress["health_ns"], _ = self.expect(["MEM-HEALTH", *health], deadline)
        self.stage = "high" if mode == "low" else "shutdown"
        return progress

    def shutdown(self, deadline_ns):
        need(self.stage == "shutdown", "Normal A shutdown requires completed memory phases")
        self.send(["POWEROFF", self.boot_nonce], deadline_ns)
        received, _ = self.expect(["G2B-POWEROFF", self.boot_nonce], deadline_ns)
        self.stage = "closed"
        return received

    def close(self):
        self.stream.close()


def check_low_before_challenge(root_dir, run_role, phase, low, trial, b_boot):
    """Require the observed below-limit control before issuing a high RUN."""
    root = Path(root_dir)
    evidence = rows(root,"memory.jsonl",live=True)
    header = evidence[0]
    samples = evidence[1:]
    ends = [i for i,r in enumerate(samples) if r.get("label") == "low-complete" and r["reason"] == "boundary"]
    need(len(ends) == 1 and samples[0]["reason"] == "pre_exec", "Missing pre-exec or completed-low sample")
    samples = samples[:ends[0]+1]
    first, last = samples[0], samples[-1]
    need(first["end_ns"] <= phase["pre_exec_ns"] < phase["baseline_start_ns"] <= low["start_ns"] and
         low["health_ns"] <= last["start_ns"] and low["verified_bytes"] == STEP, "Low control incomplete")
    scope = topology(header, phase)
    result = inspect_samples(samples,header,phase,run_role,scope,False)
    peak = max(r[2] for r in result["a_rows"])
    need(peak <= 200*MIB and result["global_oom"] == 0, "Low control exceeded peak or recorded Reef OOM")
    for member in ("a","b"):
        events = keyed(first["groups"][member]["raw"]["memory.events.local"])
        need(all(events[k] == 0 for k in EVENT_KEYS), "Fresh leaf has prior limit events")
    coverage = [first, *(s for s in samples if s["reason"]=="periodic")]
    need(len(coverage)>1 and all(s["end_ns"]-p["start_ns"] <= GAP for p,s in zip(coverage,coverage[1:]))
         and last["end_ns"]-coverage[-1]["start_ns"] <= GAP, "Low control lacked independent period coverage")
    held = hold_stats(samples,"low",{"hold_ns":low["hold_ns"],"release_ns":low["release_send_ns"]})
    peer = b_replay(rows(root,"b-work.jsonl",live=True),trial,b_boot)
    frames = [f for f in peer["frames"] if f["op"]=="W"]
    need(frames and low["start_ns"]-max(phase["baseline_start_ns"],frames[0]["start_ns"]) >= 10*NS and
         complete_work(frames,phase["baseline_start_ns"],low["start_ns"]) and
         complete_work(frames,low["hold_ns"],low["release_send_ns"]) and
         last["end_ns"]-frames[-1]["end_ns"] <= 750_000_000, "Missing timely B work at the low control")
    return {"verdict":"pass","peak_bytes":peak,"hold":held,"max_sample_gap_ns":result["max_gap"],
            "b_completed_requests":len(frames),"b_digest_at_replay":peer["digest"]}


def check_high_before_closeout(root_dir, run_role, phase, high, trial, b_boot):
    """Check live full-hold evidence. OOM attribution requires the completed kernel log."""
    if high["exit_ns"] is not None:
        need(run_role == "enforcement" and high["last_requested_bytes"] > 0
             and high["release_send_ns"] is None, "Unexpected early A exit")
        return {"verdict":"pending","reason":"Awaiting sealed A-local OOM, kernel and pidfd attribution",
                "exit_ns":high["exit_ns"]}
    root = Path(root_dir)
    evidence = rows(root,"memory.jsonl",live=True)
    header = evidence[0]
    bounds = [i for i,r in enumerate(evidence) if r.get("label") == "pre-challenge" and r["reason"]=="boundary"]
    ends = [i for i,r in enumerate(evidence) if r.get("label") == "high-complete" and r["reason"]=="boundary"]
    need(len(bounds)==len(ends)==1 and bounds[0]<ends[0], "Missing challenge sample boundaries")
    samples = evidence[bounds[0]:ends[0]+1]
    need(high["verified_bytes"] == TARGET["high"] and samples[0]["end_ns"] <= high["start_ns"] and
         high["health_ns"] <= samples[-1]["start_ns"], "Missing completed high guest load")
    data = inspect_samples(samples, header, phase, run_role, topology(header,phase), True)
    need(data["global_oom"] == 0, "Reef OOM overlaps a surviving A")
    held = hold_stats(samples,"high",{"hold_ns":high["hold_ns"],"release_ns":high["release_send_ns"]})
    if run_role == "reference":
        need(held["minimum_bytes"] >= 216*MIB, "Reference full hold did not sustain 216 MiB")
    else:
        bracket = data["max_bracket"]
        need(bracket and high["start_ns"] <= bracket[0] <= bracket[1] <= high["release_send_ns"],
             "No A-local hard-limit event bracketed within demand")
        a = data["a_rows"]
        need(all(a[-1][3][k] == a[0][3][k] for k in ("high","oom","oom_kill")),
             "Competing A limit or OOM during surviving challenge")
        inside = [r for r in a if high["start_ns"] <= r[0]["start_ns"] and
                  r[0]["end_ns"] <= high["release_send_ns"]]
        need(len(inside)>=2 and all(k in inside[0][3] and inside[-1][3][k] > inside[0][3][k]
                                   for k in ("pgscan_direct","pgsteal_direct")),
             "No direct scan and reclaim wholly inside A demand")
        need(held["maximum_bytes"] <= 208*MIB, "Surviving A full hold exceeds 208 MiB")
    peer = b_replay(rows(root,"b-work.jsonl",live=True),trial,b_boot)
    work = complete_work(peer["frames"], high["hold_ns"], high["release_send_ns"])
    need(work, "No complete B exchange during the high hold")
    return {"verdict":"pass", "hold":held, "complete_b_requests":len(work),
            "first_local_max_bracket_ns":data["max_bracket"], "max_sample_gap_ns":data["max_gap"]}
