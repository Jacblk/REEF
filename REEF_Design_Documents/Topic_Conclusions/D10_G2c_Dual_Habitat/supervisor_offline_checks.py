"""Exercise the local decision policy with synthetic Reef-clock inputs only.

Run with Python -B and redirect stdout into a new private evidence file.
"""

import dataclasses
import json
import sys
import unittest
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo

from local_supervisor import Child, Closure, Coverage, Grant, HeldGuests, Refused, SECOND as S
from local_supervisor import QMP_MAX_AGE_NS, QmpStatus, Session, Supervisor


def json_value(value):
    if dataclasses.is_dataclass(value):
        return dataclasses.asdict(value)
    if isinstance(value, bytes):
        return {"hex": value.hex()}
    return value


TRANSCRIPTS = {}
A = Child("a" * 64, 101, 25, "boot-a", "/run/test-a/serial", "1" * 32)
B = Child("b" * 64, 102, 26, "boot-b", "/run/test-b/serial", "2" * 32)
SSH = Session("boot-reef", "192.0.2.1", 49152, "192.0.2.2", 22, 123, 55, "test-session")
LIVE = HeldGuests(A, B, True, True)
EXITED = dataclasses.replace(LIVE, a_pidfd_live=False)
CLOSE = Closure(SSH, 10*S, 11*S, 10*S, 12*S, True, "journal-0")
PANIC = b"[    3.239501] Kernel panic - not syncing: Attempted to kill init! exitcode=0x00000200\r\n"


class Checks(unittest.TestCase):
    def setUp(self):
        self.trace = TRANSCRIPTS[self._testMethodName] = []

    def call(self, fn, *args):
        row = {"call": fn.__name__, "args": list(map(json_value, args))}
        self.trace.append(row)
        try:
            value = fn(*args)
        except Refused as error:
            row["refused"] = str(error)
            raise
        row["returned"] = "policy instance" if isinstance(value, Supervisor) else json_value(value)
        return value

    def arm(self, branch="healthy", *, a=A, b=B, grant_target=A, digest="c"*64,
            closure=CLOSE, expiry=200*S):
        grant = Grant("fixture-trial", "fixture-grant", branch, grant_target, expiry)
        self.policy = self.call(Supervisor, grant, a, b, SSH, 0, 0, digest)
        self.call(self.policy.close_setup, closure)

    def cover(self, end, **overrides):
        span = Coverage(SSH, self.policy.covered_until, end, self.policy.cursor,
                        f"journal-{len(self.trace)}", True, True)
        self.call(self.policy.observe, dataclasses.replace(span, **overrides))

    def release(self, now=17*S, guests=LIVE):
        self.cover(now)
        return self.call(self.policy.release, now, guests, self.qmp(now))

    def qmp(self, now):
        return QmpStatus(A, f"fixture-status-{len(self.trace)}", now, now, True, "running")

    def dispatch(self, now, intent, guests):
        # Post-panic STOP never waits on QMP. Positive panic controls omit it.
        qmp = self.qmp(now) if intent.grant.branch == "healthy" or intent.action == "inject" else None
        return self.call(self.policy.begin_dispatch, now, intent, guests, qmp)

    def inject(self):
        self.arm("panic")
        intent = self.release()
        self.assertEqual(intent.action, "inject")
        self.dispatch(17*S, intent, LIVE)
        payload = intent.injection_bytes()
        self.call(self.policy.injection_written, 17*S, A, 1024, payload, len(payload))

    def panic(self, now=19*S, source=A, offset=1024, line=PANIC):
        self.cover(now)
        return self.call(self.policy.serial_line, now, LIVE, source, offset, line)

    def test_healthy_stop_exit_and_offline_seal(self):
        self.arm()
        intent = self.release()
        self.assertEqual((intent.action, intent.grant.target), ("stop", A))
        self.dispatch(17*S, intent, LIVE)
        self.cover(32*S)
        self.call(self.policy.exited, 32*S, EXITED)
        self.cover(42*S)
        self.call(self.policy.finish_coverage, 42*S)
        self.assertEqual(self.policy.phase, "sealed")

    def test_panic_stop_without_waiting_for_a_b_reply(self):
        self.inject()
        noise = b"---[ end Kernel panic - not syncing: Attempted to kill init! exitcode=0x00000200 ]---\r\n"
        self.assertIsNone(self.panic(line=noise))
        intent = self.panic(25*S, offset=1024 + len(noise))
        self.assertEqual((intent.action, intent.grant.target), ("stop", A))
        self.dispatch(25*S, intent, LIVE)
        self.cover(40*S)
        self.call(self.policy.exited, 40*S, EXITED)
        self.cover(50*S)
        self.call(self.policy.finish_coverage, 50*S)

    def test_valid_b_target_grant_refused(self):
        with self.assertRaisesRegex(Refused, "A grant"):
            self.arm(grant_target=B)

    def test_panic_without_verified_healthy_reference_refused(self):
        with self.assertRaisesRegex(Refused, "healthy control"):
            self.arm("panic", digest=None)

    def test_overlapping_boot_or_endpoints_refused(self):
        for field in ("guest_boot", "serial", "pid", "registration_sha256"):
            with self.subTest(field=field), self.assertRaisesRegex(Refused, "overlapping"):
                self.arm(b=dataclasses.replace(B, **{field: getattr(A, field)}))

    def test_another_ssh_worker_tuple_or_boot_refused(self):
        for field, value in (("worker_start_ticks", 56), ("worker_pid", 124),
                             ("client_port", 49153), ("reef_boot", "boot-previous")):
            session = dataclasses.replace(SSH, **{field: value})
            with self.subTest(field=field), self.assertRaisesRegex(Refused, "closure identity"):
                self.arm(closure=dataclasses.replace(CLOSE, session=session))

    def test_open_alternate_path_at_closure_refused(self):
        with self.assertRaisesRegex(Refused, "inventory"):
            self.arm(closure=dataclasses.replace(CLOSE, inventory_clear=False))

    def test_short_joint_baseline_refused(self):
        with self.assertRaisesRegex(Refused, "joint baseline"):
            self.arm(closure=dataclasses.replace(CLOSE, disconnect_ns=10*S-1))

    def test_dwell_from_last_closure(self):
        self.arm()
        with self.assertRaisesRegex(Refused, "dwell"):
            self.release(17*S-1)

    def test_management_coverage_loss_refuses_further_action(self):
        for change in ({"start_ns": 12*S+1}, {"from_cursor": "wrong-cursor"},
                       {"uninterrupted": False}, {"management_absent": False}):
            self.arm()
            with self.subTest(change=change), self.assertRaisesRegex(Refused, "coverage gap"):
                self.cover(17*S, **change)
            with self.assertRaisesRegex(Refused, "unavailable"):
                self.call(self.policy.release, 17*S, LIVE)

    def test_action_without_management_watermark_refused(self):
        self.arm()
        with self.assertRaisesRegex(Refused, "offline evidence missing"):
            self.call(self.policy.release, 17*S, LIVE)

    def test_refuse_stale_or_retired_held_handles(self):
        for view in (dataclasses.replace(LIVE, a=B), dataclasses.replace(LIVE, b=A),
                     dataclasses.replace(LIVE, a=dataclasses.replace(A, start_ticks=99)),
                     dataclasses.replace(LIVE, a_pidfd_live=False),
                     dataclasses.replace(LIVE, b_pidfd_live=False)):
            self.arm()
            with self.subTest(view=view), self.assertRaisesRegex(Refused, "handle"):
                self.release(guests=view)

    def test_retarget_or_replay_at_executor_refused(self):
        self.arm()
        intent = self.release()
        other = dataclasses.replace(intent, grant=dataclasses.replace(intent.grant, target=B))
        with self.assertRaisesRegex(Refused, "unexpected or replayed"):
            self.dispatch(17*S, other, LIVE)
        self.arm()
        intent = self.release()
        self.dispatch(17*S, intent, LIVE)
        with self.assertRaisesRegex(Refused, "unexpected or replayed"):
            self.dispatch(17*S, intent, LIVE)

    def test_expired_grant_refused_at_executor(self):
        self.arm(expiry=18*S)
        intent = self.release()
        self.cover(18*S)
        with self.assertRaisesRegex(Refused, "expired"):
            self.dispatch(18*S, intent, LIVE)

    def test_serial_panic_before_injection_refused(self):
        self.arm("panic")
        self.release()
        with self.assertRaisesRegex(Refused, "panic phase"):
            self.panic()

    def test_foreign_serial_wrong_nonce_or_offset_refused(self):
        for source in (B, dataclasses.replace(A, nonce="f"*32)):
            self.inject()
            with self.subTest(source=source), self.assertRaisesRegex(Refused, "serial source"):
                self.panic(source=source)
        self.inject()
        with self.assertRaisesRegex(Refused, "serial bytes"):
            self.panic(offset=0)

    def test_wrong_panic_line_never_authorizes_stop(self):
        for line in (PANIC.replace(b"200", b"201"), b"echo " + PANIC,
                     PANIC.replace(b"Kernel panic", b"test Kernel panic")):
            self.inject()
            self.assertIsNone(self.panic(line=line))
            self.assertEqual(self.policy.phase, "awaiting_panic")

    def test_absent_panic_times_out_without_stop(self):
        self.inject()
        with self.assertRaisesRegex(Refused, "panic deadline"):
            self.cover(25*S+1)

    def test_panic_to_exit_independent_of_dispatch_to_exit(self):
        self.inject()
        intent = self.panic()
        self.cover(20*S)
        self.dispatch(20*S, intent, LIVE)
        with self.assertRaisesRegex(Refused, "panic-to-exit"):
            self.cover(34*S+1)

    def test_stop_to_exit_deadline(self):
        self.arm()
        intent = self.release()
        self.dispatch(17*S, intent, LIVE)
        with self.assertRaisesRegex(Refused, "stop-to-exit"):
            self.cover(32*S+1)

    def test_still_live_a_or_lost_b_refuses_exit(self):
        for view in (LIVE, dataclasses.replace(EXITED, b_pidfd_live=False)):
            self.arm()
            intent = self.release()
            self.dispatch(17*S, intent, LIVE)
            with self.subTest(view=view), self.assertRaisesRegex(Refused, "exit or live B"):
                self.call(self.policy.exited, 17*S, view)

    def test_post_exit_reconnect_or_early_seal_refused(self):
        for early in (False, True):
            self.arm()
            intent = self.release()
            self.dispatch(17*S, intent, LIVE)
            self.call(self.policy.exited, 17*S, EXITED)
            if early:
                with self.assertRaisesRegex(Refused, "post-exit"):
                    self.call(self.policy.finish_coverage, 17*S)
            else:
                with self.assertRaisesRegex(Refused, "reconnect"):
                    self.cover(20*S, management_absent=False)

    def test_watchdog_and_clock_regression(self):
        for end in (12*S-1, 240*S+1):
            self.arm()
            with self.subTest(end=end), self.assertRaisesRegex(Refused, "watchdog"):
                self.cover(end)

    def test_healthy_and_injection_require_fresh_a_qmp_at_release(self):
        now = 18*S
        for mode in ("healthy", "panic"):
            for changes in ({"target": B}, {"status": "paused"}, {"running": False},
                            {"requested_ns": now-QMP_MAX_AGE_NS-1},
                            {"requested_ns": now+1}, {"observed_ns": now+1}):
                self.arm(mode)
                self.cover(now)
                reading = dataclasses.replace(self.qmp(now), **changes)
                with self.subTest(mode=mode, changes=changes), self.assertRaisesRegex(Refused, "fresh A"):
                    self.call(self.policy.release, now, LIVE, reading)

    def test_healthy_and_injection_recheck_at_actual_dispatch(self):
        for mode in ("healthy", "panic"):
            for defect in ("missing", "replay", "A became paused", "another target"):
                self.arm(mode)
                self.cover(17*S)
                initial = self.qmp(17*S)
                intent = self.call(self.policy.release, 17*S, LIVE, initial)
                self.cover(18*S)
                reading = {"missing": None, "replay": dataclasses.replace(initial, requested_ns=18*S,
                           observed_ns=18*S), "A became paused": dataclasses.replace(self.qmp(18*S),
                           running=False, status="paused"), "another target": dataclasses.replace(
                           self.qmp(18*S), target=B)}[defect]
                with self.subTest(mode=mode, defect=defect), self.assertRaisesRegex(Refused, "fresh A"):
                    self.call(self.policy.begin_dispatch, 18*S, intent, LIVE, reading)

    def test_reject_injection_delivered_at_or_after_grant_expiry(self):
        for actual in (18*S, 18*S + 1):
            self.arm("panic", expiry=18*S)
            intent = self.release()
            self.dispatch(17*S, intent, LIVE)
            self.cover(actual)
            with self.subTest(actual=actual), self.assertRaisesRegex(Refused, "expired before injection"):
                payload = intent.injection_bytes()
                self.call(self.policy.injection_written, actual, A, 1024, payload, len(payload))
            self.assertEqual(self.policy.phase, "refused")

    def test_partial_uncertain_or_wrong_injection_never_arms_panic(self):
        valid = ("REJECT-FOR-G2C " + A.nonce + "\n").encode("ascii")
        for payload, count in ((valid, None), (valid, len(valid)-1), (b"OTHER\n", 6)):
            self.arm("panic")
            intent = self.release()
            self.dispatch(17*S, intent, LIVE)
            with self.assertRaisesRegex(Refused, "partial, uncertain or substituted"):
                self.call(self.policy.injection_written, 17*S, A, 1024, payload, count)


if __name__ == "__main__":
    stamp = datetime.now(ZoneInfo("America/New_York")).isoformat(timespec="microseconds")
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Checks)
    result = unittest.TestResult()
    suite.run(result)
    sources = (Path(__file__), Path(__file__).with_name("local_supervisor.py"))
    report = {"scope": "Synthetic inputs; local policy controls only. No Reef, SSH, KVM, "
              "serial port, pidfd, receiver, signal or B application was exercised.",
              "started_ny": stamp, "timezone": "America/New_York", "python": sys.version,
              "source_sha256": {p.name: sha256(p.read_bytes()).hexdigest() for p in sources},
              "tests": result.testsRun, "passed": result.wasSuccessful(),
              "failures": [(case.id(), why) for case, why in result.failures + result.errors],
              "synthetic_event_traces": TRANSCRIPTS}
    print(json.dumps(report, indent=2))
    sys.exit(0 if report["passed"] else 1)
