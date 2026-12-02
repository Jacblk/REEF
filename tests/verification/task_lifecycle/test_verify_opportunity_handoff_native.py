"""Controls for the case-bound native admission and calibrated execution evidence."""

from hashlib import sha256
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from tests.verification.task_lifecycle.test_verify_opportunity_proof import generated_proof, reseal
from verification.task_lifecycle.verify_opportunity_proof import approved_binding, lines
from verification.task_lifecycle.verify_opportunity_handoff_native import state, verify_native
from verification.task_lifecycle.verify_task_proof import InvalidProof, canonical, load


class HandoffNativeProofTests(unittest.TestCase):
    def test_native_positive_fixture_and_missing_original_sender_peer(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch) / "proof"
            args = synthetic_native_handoff(root)
            verify_native(root, *args)
            rows = lines(root, "handoff/receive-transport.jsonl")
            rows[0]["peer"]["pid"] = 999999
            (root / "handoff/receive-transport.jsonl").write_bytes(b"".join(canonical(r) + b"\n" for r in rows))
            with self.assertRaisesRegex(InvalidProof, "unique identity-worker"):
                verify_native(root, *args)

    def test_early_claim_cannot_be_attributed_to_the_successor(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch) / "proof"
            manifest, pin, case, policy, events, receipt, handoff = synthetic_native_handoff(root)
            # Leave the stored claim and replay intact; contradict them with a later observed release.
            handoff["dispatch_released_ns"] = events["claim"]["claimed_monotonic_ns"] + 1
            with self.assertRaisesRegex(InvalidProof, "Claim or actual launch"):
                verify_native(root, manifest, pin, case, policy, events, receipt, handoff)

    def test_case_and_start_ceiling_are_both_bound_to_the_original_approval(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch) / "proof"
            generated_proof(root, "decline")
            manifest = load(root / "manifest.json")
            path = root / "approved-binding.json"
            approved = load(path)
            approved.update(format="reef-native-opportunity-handoff-run-v1", handoff_case="revoked")
            approved["authorization"]["scope"] = "native-opportunity-handoff"
            path.write_bytes(canonical(approved))
            pin = manifest["approved_binding_sha256"] = sha256(path.read_bytes()).hexdigest()
            with self.assertRaises(InvalidProof):
                approved_binding(root, manifest, pin, handoff_case="revoked")
            approved["limits"]["starts"] = 1
            path.write_bytes(canonical(approved))
            pin = manifest["approved_binding_sha256"] = sha256(path.read_bytes()).hexdigest()
            self.assertEqual(approved_binding(root, manifest, pin, handoff_case="revoked"), approved)
            with self.assertRaises(InvalidProof):
                approved_binding(root, manifest, pin, handoff_case="expired")


def synthetic_native_handoff(root):
    """Build a verifier control from generated records only. No Habitat is run."""
    generated_proof(root, "decline", extra_sources=("opportunity_handoff.py", "task_live_opportunity_handoff.py",
                                                    "verify_opportunity_handoff_native.py"))
    (root / "handoff").mkdir()
    def read(name):
        return load(root / name)
    def write(name, obj):
        (root / name).write_bytes(canonical(obj) + b"\n")
    def save_lines(name, rows):
        (root / name).write_bytes(b"".join(canonical(row) + b"\n" for row in rows))
    t0, second = 1_800_000_000_000_000_000, 1_000_000_000
    def clock(seconds):
        return {"time_ns": t0 + int(seconds * second), "monotonic_ns": int(seconds * second)}
    approved = read("approved-binding.json")
    approved.update(format="reef-native-opportunity-handoff-run-v1", handoff_case="valid")
    approved["authorization"]["scope"] = "native-opportunity-handoff"
    write("approved-binding.json", approved)
    manifest = read("manifest.json")
    pin = sha256((root / "approved-binding.json").read_bytes()).hexdigest()
    manifest.update(format="reef-native-opportunity-handoff-proof-v1", handoff_case="valid", approved_binding_sha256=pin)
    write("manifest.json", manifest)
    replay = read("opportunity-replay.json")
    events = {k: v for k, v in replay["before"].items() if k in ("adoption", "queue", "claim", "launch", "completion")}
    policy = approved["wake_policy"]
    rows = lines(root, "opportunity-dispatch.jsonl")
    original = rows[2]["lookup"]
    receipt = original["result"]["receipt"]
    queued = state(policy, "queued", {k: events[k] for k in ("adoption", "queue")})
    write("handoff/control.json", {"case": "valid", "before": clock(18), "after": clock(19),
          "state_before": queued, "state_after": queued, "revocation": None})
    handoff = {"kill": {"exited_ns": 17 * second}, "receiver": {"pid": 301, "monotonic_ns": 16 * second},
               "successor": {"pid": 302, "monotonic_ns": 20 * second},
               "dispatch_released_ns": 21 * second, "completed_ns": int(25.5 * second)}
    write("handoff/receive.json", {"case": "valid", "pid": 301, "phase": "receive", "receipt": receipt,
          "lookup": original, "socket_inode": 480, "queue": events["queue"], **clock(15.5)})
    claim = replay["claim"] | {"reason": None}
    write("handoff/dispatch.json", {"case": "valid", "pid": 302, "phase": "dispatch", "receipt": receipt,
          "lookup": original, "socket_inode": 481, "claim": claim, **clock(25.4), "launch_request": {
            "claim_operation": policy["claim_operation"], "operation_id": policy["launch_operation"],
            "unit": events["launch"]["unit"]}})
    write("handoff/replay.json", {"before": replay["before"], "after": replay["after"], "starts": 2, "claim": claim,
          "launch": replay["launch"] | {"result": None}, "started_ns": clock(40.2)["time_ns"],
          "finished_ns": clock(40.5)["time_ns"], "started_monotonic_ns": clock(40.2)["monotonic_ns"],
          "finished_monotonic_ns": clock(40.5)["monotonic_ns"]})
    all_workers = lines(root, "workers.jsonl")
    original_workers = [row for row in all_workers if row["role"] == "A" and row["request"]["mode"] != "memory"
                        and row["request"]["socket"].endswith("/messages.sock")]
    all_transport = lines(root, "message-transport.jsonl")
    for phase, pid, workers in (("receive", 301, [original_workers[0], original_workers[2]]),
                                 ("dispatch", 302, [original_workers[2]])):
        records, peers = [], []
        for worker in deepcopy(workers):
            peer, = [deepcopy(r) for r in all_transport if r["peer"]["pid"] == worker["observed_identity"]["pid"]]
            if phase == "dispatch":
                for r in (worker, peer):
                    for key in ("started_ns", "finished_ns"):
                        r[key] += 10 * second
            worker["request"]["socket"] = worker["request"]["socket"].removesuffix("messages.sock") + "handoff-inbox.sock"
            for r in (worker, peer):
                r.update(coordinator_pid=pid, phase=phase)
            records.append(worker)
            peers.append(peer)
        save_lines("handoff/" + phase + "-workers.jsonl", records)
        save_lines("handoff/" + phase + "-transport.jsonl", peers)
        observation = dict(rows[3 if phase == "receive" else 5], label=phase, coordinator_pid=pid, phase=phase)
        save_lines("handoff/" + phase + "-observations.jsonl", [observation])
    main_workers = [w for w in all_workers if w not in original_workers and
                    (w["role"] == "B" or not w["request"].get("socket", "").endswith("/opportunities.sock"))]
    save_lines("workers.jsonl", main_workers)
    remaining = {w["observed_identity"]["pid"] for w in main_workers}
    for name in ("message-transport.jsonl", "opportunity-transport.jsonl"):
        save_lines(name, [r for r in lines(root, name) if r["peer"]["pid"] in remaining])
    quiet = read("quiet-observation.json")
    quiet.update(started_ns=t0 + quiet["started_monotonic_ns"], finished_ns=t0 + quiet["finished_monotonic_ns"])
    write("quiet-observation.json", quiet)
    reseal(root)
    return read("manifest.json"), pin, "valid", policy, events, receipt, handoff
