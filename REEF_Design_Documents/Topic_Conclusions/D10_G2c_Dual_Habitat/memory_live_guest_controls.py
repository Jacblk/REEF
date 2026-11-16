"""Exercise the live memory driver's serial and admission paths using local synthetic evidence."""
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

from cpu_grade import rows
from memory_grade_controls import make_case
from memory_live_guest import MemoryGuest, check_high_before_closeout, check_low_before_challenge
from memory_protocol import replay_a
from memory_replay_controls import A_BOOT, B_BOOT, NS, TRIAL, b_trace, save_trace


class Clock:
    def __init__(self):
        self.offset = 0

    def monotonic_ns(self):
        return time.monotonic_ns() + self.offset

    sleep = staticmethod(time.sleep)


class Sampler:
    def __init__(self,clock):
        self.clock = clock
        self.holds = []

    def hold_endpoints(self, mode, ack, guard):
        guard()
        self.holds.append(mode)
        self.clock.offset += 5*NS
        guard()


def guest_peer(sock, scenario, exited):
    """Independent guest reply model. The two test sockets never listen on a network."""
    def emit(txt):
        sock.sendall((txt+"\n").encode("ascii"))

    with sock, sock.makefile("rb") as commands:
        emit("[    0.021777] Boot diagnostic")
        emit("G2B-READY")
        try:
            for cmd in commands:
                fields = cmd.decode("ascii").strip().split(" ")
                verb = fields[0]
                if verb == "CHALLENGE":
                    emit(f"G2B-REPLY {fields[1]} 7.0.0-30-generic {A_BOOT}")
                elif verb == "CAPS":
                    emit("MEM-CAPS "+" ".join(fields[1:])+" 4194304 134217728 4194304 250 33554432 30000")
                elif verb == "RUN":
                    binding = " ".join(fields[1:])
                    mode = fields[-1]
                    target = 4194304 if mode == "low" else 134217728
                    emit(f"MEM-ACK {binding} 4096 {target}")
                    for i in range(1,target//4194304+1):
                        reserve = 4194304 if scenario == "reserve" else 201326592
                        step = f"{binding} {i} {i*4194304} {reserve} {i*250_000_000}"
                        emit("MEM-BEGIN "+step)
                        if scenario=="oom" and mode=="high":
                            exited.set()
                            return
                        emit("MEM-STEP "+step)
                    emit(f"MEM-HOLD {binding} {target}")
                elif verb == "RELEASE":
                    emit(f"MEM-RELEASED {binding} {fields[-1]} {target}")
                elif verb == "HEALTH":
                    emit("MEM-HEALTH "+" ".join(fields[1:]))
                elif verb == "POWEROFF":
                    emit("G2B-POWEROFF "+fields[1])
                    return
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return


class LiveGuestControls(unittest.TestCase):
    def exchange(self, root, scenario):
        client, server = socket.socketpair()
        exited = threading.Event()
        clock = Clock()
        sampler = Sampler(clock)
        worker = threading.Thread(target=guest_peer,args=(server,scenario,exited),daemon=True)
        worker.start()
        when = None

        def observe_exit():
            nonlocal when
            if exited.is_set() and when is None:
                when = clock.monotonic_ns()
            return when

        with client, patch("memory_live_guest.time",clock):
            guest = MemoryGuest(client, root, lambda:None, observe_exit, TRIAL)
            try:
                self.assertEqual(guest.boot(clock.monotonic_ns()+NS),("7.0.0-30-generic",A_BOOT))
                guest.capabilities()
                guest.exercise("low",sampler,"reference")
                result = guest.exercise("high",sampler,"enforcement" if scenario=="oom" else "reference")
                if result["exit_ns"] is None:
                    guest.shutdown(clock.monotonic_ns()+NS)
            finally:
                guest.close()
        worker.join(2)
        return result,sampler.holds

    def test_reference_run_feeds_independent_byte_replay(self):
        with TemporaryDirectory() as tmp:
            result,holds = self.exchange(Path(tmp),"normal")
            replay = replay_a(rows(tmp,"a-serial.jsonl"),TRIAL,A_BOOT,"7.0.0-30-generic")
            self.assertEqual(result["release_send_ns"],replay["high"]["release_send_ns"])
            self.assertEqual((result["verified_bytes"],holds),(134217728,["low","high"]))
            self.assertIsNotNone(replay["shutdown_ack_ns"])

    def test_zero_completed_steps_at_external_exit(self):
        with TemporaryDirectory() as tmp:
            result,holds = self.exchange(Path(tmp),"oom")
            replay = replay_a(rows(tmp,"a-serial.jsonl"),TRIAL,A_BOOT,"7.0.0-30-generic",allow_interrupted=True)
            self.assertEqual((result["verified_bytes"],replay["high"]["last_requested_bytes"],holds),
                             (0,4194304,["low"]))

    def test_reserve_failure_stops_before_high(self):
        with TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError,"pre-step reserve"):
                self.exchange(Path(tmp),"reserve")
            sent = [bytes.fromhex(r["raw_hex"]) for r in rows(tmp,"a-serial.jsonl") if r["event"]=="tx"]
            self.assertFalse(any(x.endswith(b" high\n") for x in sent))

    def test_live_low_gate_accepts_or_refuses_same_capture(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            phase = make_case(root,"reference")
            phase["baseline_start_ns"] = 2*NS
            capture = rows(root,"memory.jsonl")
            end = next(i for i,r in enumerate(capture) if r.get("label")=="pre-challenge")
            capture = capture[:end+1]
            capture[-1]["label"] = "low-complete"
            save_trace(root,"memory.jsonl",capture)
            stop = capture[-1]["start_ns"]
            save_trace(root,"b-work.jsonl",b_trace(TRIAL,B_BOOT,stop))
            low = dict(start_ns=12_500_000_000,hold_ns=13*NS,release_send_ns=18_100_000_000,
                       health_ns=18_130_000_000,verified_bytes=4194304)
            result = check_low_before_challenge(root,"reference",phase,low,TRIAL,B_BOOT)
            self.assertEqual(result["verdict"],"pass")
            capture[-1]["groups"]["a"]["raw"]["memory.peak"] = str(201*1024**2)
            save_trace(root,"memory.jsonl",capture)
            with self.assertRaisesRegex(ValueError,"exceeded peak"):
                check_low_before_challenge(root,"reference",phase,low,TRIAL,B_BOOT)

    def test_surviving_challenge_matches_reference_and_enforced_costs(self):
        for role in ("reference","enforcement"):
            with self.subTest(role=role), TemporaryDirectory() as tmp:
                root = Path(tmp)
                phase = make_case(root,role)
                capture = rows(root,"memory.jsonl")
                end = next(i for i,r in enumerate(capture) if r.get("start_ns",0)>=34*NS)
                capture = capture[:end+1]
                capture[-1].update(reason="boundary",label="high-complete")
                save_trace(root,"memory.jsonl",capture)
                save_trace(root,"b-work.jsonl",b_trace(TRIAL,B_BOOT,34*NS))
                high = dict(start_ns=20*NS,hold_ns=28_100_000_000,release_send_ns=33_200_000_000,
                            health_ns=33_235_000_000,verified_bytes=134217728,exit_ns=None)
                result = check_high_before_closeout(root,role,phase,high,TRIAL,B_BOOT)
                self.assertEqual(result["verdict"],"pass")
                self.assertGreater(result["complete_b_requests"],0)

    def test_live_oom_cannot_self_certify(self):
        high = dict(exit_ns=123,last_requested_bytes=4194304,release_send_ns=None)
        self.assertEqual(check_high_before_closeout(None,"enforcement",None,high,None,None)["verdict"],"pending")


if __name__ == "__main__":
    unittest.main()
