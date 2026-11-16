"""Replay A's raw serial exchange, preserving Reef and guest clock domains."""
import re
from uuid import UUID

from cpu_grade import NS, need


STEP = 4 * 1024**2
TARGET = {"low": STEP, "high": 32 * STEP}
GUEST_RESERVE = 32 * 1024**2
CAPS = ["4194304", "134217728", "4194304", "250", "33554432", "30000"]
KERNEL_LINE = re.compile(r"^(?:<\d+>)?\[\s*\d+\.\d+\]")


def frames(records):
    """TX records contain a whole command. RX records may split or join lines."""
    pending = bytearray()
    previous = 0
    for row in records:
        direction = row["event"]
        start, end = row["start_ns"], row["end_ns"]
        need(type(start) is int and type(end) is int and 0 < start <= end and start >= previous,
             "Unordered A serial capture")
        previous = end
        data = bytes.fromhex(row["raw_hex"])
        need(0 < len(data) <= 16384, "Empty or oversized A serial record")
        if direction == "tx":
            need(not pending and data.endswith(b"\n") and data.count(b"\n") == 1,
                 "Incomplete A command or unfinished earlier response")
            yield direction, start, end, data[:-1].decode("ascii")
        else:
            need(direction == "rx", "Unknown A serial record")
            pending.extend(data)
            while b"\n" in pending:
                part, _, pending = pending.partition(b"\n")
                need(len(part) <= 8192, "Oversized A serial line")
                line = part.removesuffix(b"\r").decode("ascii")
                if KERNEL_LINE.match(line) or line.startswith("MEM-GUEST-KERNEL "):
                    need(not re.search(r"out of memory|oom[-_ ]kill|killed process", line, re.I),
                         "A guest kernel reported an OOM: "+line[:512])
                elif line:
                    yield direction, end, end, line
            need(len(pending) <= 8192, "Unterminated A serial line exceeds budget")
    need(not pending, "Incomplete final serial line")


class Exchange:
    def __init__(self, records):
        self.frames = iter(frames(records))
        self.next = next(self.frames, None)
        self.nonces = set()

    def read(self, direction, prefix, extras=0):
        need(self.next is not None and self.next[0] == direction, f"Missing A {prefix[0]} {direction}")
        _, start, end, line = self.next
        words = line.split(" ")
        if direction == "rx" and words[0] in ("MEM-ERROR", "MEM-GUEST-ERROR"):
            raise ValueError("Guest reported: " + line)
        need(len(words) == len(prefix) + extras and words[:len(prefix)] == prefix,
             f"Unexpected A serial bytes while checking {prefix[0]}")
        self.next = next(self.frames, None)
        return start, end, words[len(prefix):]

    def nonce(self, value):
        need(re.fullmatch(r"[0-9a-f]{32}", value) and value not in self.nonces, "Invalid or reused A nonce")
        self.nonces.add(value)
        return value


def replay_mode(stream, base, mode, interrupted):
    start, _, args = stream.read("tx", ["RUN", *base], 2)
    nonce = stream.nonce(args[0])
    need(args[1] == mode, "Unexpected A load order")
    bound = [*base, nonce, mode]
    _, ack, args = stream.read("rx", ["MEM-ACK", *bound], 2)
    page, target = map(int, args)
    need(0 < page <= STEP and not page & (page-1) and STEP % page == 0 and target == TARGET[mode],
         "Unbound guest page size or target")
    result = dict(start_ns=start, ack_ns=ack, hold_ns=None, release_send_ns=None, release_ns=None,
                  health_ns=None, page_bytes=page, target_bytes=target,
                  last_requested_bytes=0, last_step=0, verified_bytes=0, last_progress_ns=ack)
    guest_last = None
    for step in range(1, target//STEP+1):
        if interrupted and stream.next is None:
            break
        _, begin, args = stream.read("rx", ["MEM-BEGIN", *bound], 4)
        index, requested, available, guest_ns = map(int, args)
        need(index == step and requested == step*STEP and available >= STEP+GUEST_RESERVE,
             "Guest step, requested bytes or pre-step reserve differs")
        need(guest_ns > 0 and (guest_last is None or guest_ns-guest_last >= NS//4),
             "Guest step clock or cadence differs")
        result.update(last_requested_bytes=requested, last_progress_ns=begin)
        if interrupted and stream.next is None:
            return result
        _, end, _ = stream.read("rx", ["MEM-STEP", *bound, *args])
        need(end-ack <= 30*NS, "Guest load exceeded 30 seconds on Reef")
        result.update(last_step=step, verified_bytes=requested, last_progress_ns=end)
        guest_last = guest_ns
    if interrupted and stream.next is None:
        return result
    _, hold, _ = stream.read("rx", ["MEM-HOLD", *bound, str(target)])
    result.update(hold_ns=hold, last_progress_ns=hold)
    if interrupted and stream.next is None:
        return result
    release, _, args = stream.read("tx", ["RELEASE", *base, nonce], 1)
    release_nonce = stream.nonce(args[0])
    _, end, _ = stream.read("rx", ["MEM-RELEASED", *bound, release_nonce, str(target)])
    need(release-hold >= 5*NS and end-ack <= 30*NS, "Guest hold or command deadline differs")
    _, _, args = stream.read("tx", ["HEALTH", *base], 1)
    _, health, _ = stream.read("rx", ["MEM-HEALTH", *base, stream.nonce(args[0])])
    result.update(release_send_ns=release, release_ns=end, health_ns=health)
    return result


def replay_a(records, trial, a_boot, kernel_release, *, allow_interrupted=False):
    """Only the enforcement challenge may end early, pending independent pidfd/OOM proof."""
    stream = Exchange(records)
    base = [UUID(trial).hex, str(UUID(a_boot))]
    stream.read("rx", ["G2B-READY"])
    _, _, args = stream.read("tx", ["CHALLENGE"], 1)
    boot_nonce = stream.nonce(args[0])
    stream.read("rx", ["G2B-REPLY", boot_nonce, kernel_release, base[1]])
    _, _, args = stream.read("tx", ["CAPS", *base], 1)
    stream.read("rx", ["MEM-CAPS", *base, stream.nonce(args[0]), *CAPS])
    low = replay_mode(stream, base, "low", False)
    high = replay_mode(stream, base, "high", allow_interrupted)
    shutdown = None
    if stream.next is not None:
        stream.read("tx", ["POWEROFF", boot_nonce])
        _, shutdown, _ = stream.read("rx", ["G2B-POWEROFF", boot_nonce])
    need(stream.next is None, "Unexpected serial traffic after closeout")
    return {"low": low, "high": high, "shutdown_ack_ns": shutdown}
