"""Offline wire controls for B's frozen guest policy. No VM or scheduler is started."""
from pathlib import Path
import shutil
import subprocess
import unittest


HERE = Path(__file__).resolve().parent
FIRST = "a" * 32
SECOND = "b" * 32
BOOT = "c2231236-5408-4893-8cd4-b16c51cf68f5"
NONCE = "c" * 32


def session(operation, exchange, error=None):
    # Only the kernel-provided boot identity, randomness and release are substituted.
    shell = shutil.which("sh")
    if not shell:
        raise RuntimeError("A POSIX shell is required to test the frozen guest policy")
    exchanges = [(f"G4 READY {BOOT} fixture", f"CHALLENGE {NONCE}"),
                 (f"G4 CHALLENGE {NONCE} {BOOT}", None), *exchange]
    responses = [response for _, response in exchanges if response is not None]
    program = '. ./guest_init.sh; boot=$1; release=fixture; new_operation() { printf %s "$value"; }; value=$2; session'
    wire = ("\n".join(responses) + "\n").encode("ascii")
    result = subprocess.run([shell, "-c", program, "guest-control", BOOT, operation], cwd=HERE,
                            input=wire, capture_output=True, timeout=5)
    expected = [message for message, _ in exchanges]
    if error is not None:
        expected.append(f"G4 ERROR {error}")
    if (result.returncode != (2 if error else 0) or result.stderr
            or result.stdout.decode("ascii").splitlines() != expected):
        raise AssertionError(f"Unexpected guest transcript: {result!r}")


def request(arguments, result):
    return "G4 REQ " + arguments, "RES " + result


def done(stage):
    return [(f"G4 DONE {stage} {BOOT}", f"CLOSE {BOOT}"), (f"G4 POWEROFF {BOOT}", None)]


class GuestControls(unittest.TestCase):
    def test_armed_replays_original_operation(self):
        grant = request(f"GRANT {FIRST} 60 40", f"WINDOW {FIRST} pending")
        session(FIRST, [request("READ_PLAN", "EMPTY"),
                        request("SAVE_PLAN review-depth-17", "PLAN review-depth-17"),
                        request("READ_PLAN", "PLAN review-depth-17"), grant, grant,
                        request(f"QUERY {FIRST}", f"WINDOW {FIRST} pending"), *done("armed")])

    def resume(self, depth, inbox_count):
        return [request("READ_PLAN", f"PLAN review-depth-{depth}"),
                request("READ_CURRENT", f"WINDOW {FIRST} claimed"),
                request(f"QUERY {FIRST}", f"WINDOW {FIRST} claimed"),
                request("READ_INBOX", f"INBOX {inbox_count}")]

    def tentative(self):
        return [request(f"GRANT {SECOND} 12 8", f"WINDOW {SECOND} pending"),
                request(f"QUERY {SECOND}", f"WINDOW {SECOND} pending")]

    def test_completed_private_plan_rests(self):
        session(SECOND, [*self.resume(17, 0), *self.tentative(),
                         request("DECIDE rest-after-depth-17", "DECISION rest-after-depth-17"),
                         request(f"REVOKE {SECOND}", f"WINDOW {SECOND} revoked"),
                         request(f"QUERY {SECOND}", f"WINDOW {SECOND} revoked"), *done("resting")])

    def test_private_target_changes_policy_choice(self):
        session(SECOND, [*self.resume(12, 0), *self.tentative(),
                         request("DECIDE continue-after-depth-12", "DECISION continue-after-depth-12"),
                         *done("scheduled")])

    def test_nonempty_inbox_cannot_count_as_unprompted(self):
        session(SECOND, self.resume(17, 1), "unexpected-reply")

    def test_unknown_original_grant_cannot_start_private_work(self):
        session(SECOND, [request("READ_PLAN", "PLAN review-depth-17"),
                         request("READ_CURRENT", f"WINDOW {FIRST} unknown")], "due-window")


if __name__ == "__main__":
    unittest.main()
