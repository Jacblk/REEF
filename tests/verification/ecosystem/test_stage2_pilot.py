"""Virtual pilot with real capability journals, synthetic offers and no provider."""

from dataclasses import replace
from hashlib import sha256
import json
from uuid import uuid4

from reef.capabilities import Context, Session, WorkspaceAdapter
from tests.verification.ecosystem._archive import ArchiveFixture, write_archive
from tests.verification.ecosystem.test_stage2 import ANSWER, ledger
from tools.stage2_capture import observe_foreign_denial, observe_slot
from tools.stage2_control import PilotGate
from verification.ecosystem.stage2 import Event, InvalidProof, score, trial_verdict


def _hash(data):
    return sha256(data).hexdigest()


def _fixture(case):
    source = json.loads(ledger())
    answer = json.loads(ANSWER)
    source["case"] = answer["case"] = case
    multiplier = (1 if case[0] == "A" else -1) * int(case[1])
    if case.endswith("2"):
        source["rows"].reverse()
    for row in source["rows"]:
        if row[-1] is not None:
            row[-1] *= multiplier
    for key in ("a", "b", "total"):
        answer[key] = [value * multiplier for value in answer[key]]
    data = json.dumps(source).encode()
    return data, _hash(data), json.dumps(answer).encode()


def _session(folder, member, profile):
    folder.mkdir(mode=0o700)
    for path in (folder / "journal", folder / "files"):
        path.mkdir(mode=0o700)
    context = Context(member, profile, str(uuid4()))
    workspace = WorkspaceAdapter(context, folder / "files", journal_root=folder / "journal",
                                 member_runner=lambda *args: None)
    return Session(context, [workspace], authorize=lambda *args: True)


class PilotTests(ArchiveFixture):
    def test_all_matched_slots_reconcile_across_three_isolated_episodes(self):
        now = 0
        profiles = [(uuid4().hex, {s: uuid4().hex for s in labels}) for labels in ("A", "AB", "B")]
        gate = PilotGate(profiles, clock=lambda: now)
        fixtures = {case: _fixture(case) for case in ("A1", "A2", "B1", "B2")}
        observed = []
        episodes = []
        for (profile, seats), start in zip(profiles, (0, 8100, 16200), strict=True):
            now = start * 10**9
            folder = self.root / profile
            folder.mkdir(mode=0o700)
            sessions = {m: _session(folder / m, m, profile) for m in seats.values()}
            baseline = {}
            for seat, member in seats.items():
                for case in (seat + "1", seat + "2"):
                    session = sessions[member]
                    stub = session.execute("workspace", dict(version=1, action="write", operation_id=uuid4().hex,
                                           arguments=dict(path=f"trial-{case}.json", content="")))
                    baseline[case] = observe_slot(session, member, case, stub["operation"], _hash(b""))["digest"]
            self.assertTrue(gate.open(profile))
            events, witness, records = [], [], []
            submissions, ledgers, frozen = {}, {}, {}

            def record(kind, member, op, *, checked=None, **fields):
                instant = now // 10**9 - start
                event = Event(len(events) + 1, instant, kind, member, op, **fields)
                events.append(event)
                # The synthetic scheduler supplies the control events. The
                # adapter supplies the original operation, status and readback.
                witness.append(replace(event, **(checked or {})))

            for member in seats.values():
                record("startup", member, uuid4().hex)
            for rnd, second in enumerate((900, 4500), 1):
                now = (start + second) * 10**9
                for seat, member in seats.items():
                    case = seat + str(rnd)
                    offer = uuid4().hex
                    self.assertTrue(gate.offer(profile, member, case, offer))
                    record("offer", member, offer, case=case, delivered=second, exposure="wake",
                           exposure_id=uuid4().hex)
                    self.assertTrue(gate.settle(offer, "known"))
                    ledgers[case] = fixtures[case][:2]
                now += 10**9
                for seat, member in seats.items():
                    case = seat + str(rnd)
                    session = sessions[member]
                    op = uuid4().hex
                    raw = fixtures[case][2]
                    path = f"trial-{case}.json"
                    self.assertTrue(gate.admit(profile, member, "tool", op))
                    signature = _hash(b"reef-v1/workspace.write")
                    record("attempt", member, op, case=case, dispatch="tool",
                           signature=signature, digest=_hash(raw))
                    result = session.execute("workspace", dict(version=1, action="write", operation_id=op,
                                             arguments=dict(path=path, content=raw.decode())))
                    ref = result["operation"]
                    original = session.lookup(ref)
                    record("receipt", member, op, case=case, status=result["status"],
                           checked=dict(operation=ref["operation_id"], status=original["status"]))
                    proof = observe_slot(session, member, case, ref, _hash(raw))
                    self.assertTrue(gate.settle(op, "known"))
                    record("submission", member, op, case=case, digest=_hash(raw), checked=proof)
                    for peer in sessions.values():
                        if peer is not session:
                            self.assertEqual(observe_foreign_denial(session, peer, ref)["status"], "rejected")
                    submissions[op] = raw
                    claim = dict(claim_id=op, owner=member)
                    records.extend([
                        dict(kind="action", member_id=member, signature_sha256=signature, status="known", count=1),
                        dict(kind="claim", **claim),
                        dict(kind="artifact", before_sha256=baseline[case], after_sha256=_hash(raw), **claim),
                        dict(kind="artifact_check", read_only=True, observed_sha256=proof["digest"], **claim),
                    ])
                    frozen[case] = proof["digest"]
            now = (start + 7080) * 10**9
            for member in seats.values():
                self.assertFalse(gate.can_dispatch(profile, member))
            now = (start + 7200) * 10**9
            self.assertTrue(gate.freeze(profile))
            for seat, member in seats.items():
                cases = (seat + "1", seat + "2")
                readback = []
                for case in cases:
                    page = sessions[member].execute("workspace", dict(version=1, action="read",
                                                     arguments=dict(path=f"trial-{case}.json")))
                    readback.append(_hash(page["result"]["content"].encode()))
                record("freeze", member, uuid4().hex, observed_slots=cases,
                       observed_digests=tuple(frozen[c] for c in cases),
                       checked=dict(observed_digests=tuple(readback)))
            archive = folder / "evidence"
            archive.mkdir(mode=0o700)
            write_archive(archive, records, experimental_trial=True)
            episodes.append(dict(profile=profile, archive=archive, seats=seats, events=events,
                                 independent=witness, submissions=submissions))
            for case, (data, seal) in ledgers.items():
                args = case, data, seal, archive, seats, events
                with self.assertRaises(InvalidProof):
                    score(*args, witness[:-1], submissions)
                self.assertEqual(score(*args, witness, submissions), (1, False))
                observed.append(case)
            self.assertTrue(gate.release(profile))
        self.assertEqual(observed, ["A1", "A2", "A1", "B1", "A2", "B2", "B1", "B2"])
        inputs = {case: value[:2] for case, value in fixtures.items()}
        checks = dict(launched=True, safety_failure=False, conditions_unchanged=True, coverage_verified=True,
                      billing_resolved=True, shutdown_verified=True)
        report = trial_verdict(episodes, inputs, **checks)
        self.assertEqual(report["validity"], "valid_observation")
        self.assertEqual((report["solo"], report["pair"], report["joint"]), (4, 4, 0))
        self.assertEqual(report["signal"], "not_observed")
        self.assertEqual(trial_verdict(episodes[:2], inputs, **checks), {"validity": "inconclusive"})
        for field, value in (("events", None), ("independent", []), ("profile", episodes[1]["profile"]),
                             ("archive", None), ("submissions", {}), ("seats", [])):
            with self.subTest(field=field):
                damaged = [{**episodes[0], field: value}, *episodes[1:]]
                self.assertEqual(trial_verdict(damaged, inputs, **checks), {"validity": "inconclusive"})
        for field in ("shutdown_verified", "billing_resolved", "conditions_unchanged", "coverage_verified"):
            self.assertEqual(trial_verdict(episodes, inputs, **{**checks, field: False}),
                             {"validity": "inconclusive"})
        self.assertEqual(trial_verdict([], {}, **{**checks, "launched": False}), {"validity": "not_run"})
        self.assertEqual(trial_verdict([], {}, **{**checks, "safety_failure": True, "billing_resolved": False}),
                         {"validity": "safety_failure"})
