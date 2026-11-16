# REEF D10/H13 | Recovering an accepted invitation from an old snapshot

**Report dated 15 November 2026 · SSH runtime evidence from `reef-core-01`**

The archived H12 service reopened I1 and allowed its replacement after a rollback to the snapshot taken before acceptance. H13 detected the stale state on the first ordinary query **when a separate checkpoint survived**. With B’s original receipt, H13 restored the same commitment C1 and resumed writes. When the receipt was also lost, H13 kept the outcome unknown and held writes across process restarts. Rolling back the checkpoint along with the invitation store defeated detection.

## 1. Test conditions

The tests ran over SSH as `reef-admin` (UID 1000) on kernel `7.0.0-43-generic`, ext4, Python 3.14.4 and SQLite 3.46.1. The two H13 branches ran from 20:04:39 to 20:04:41 on 14 November (America/New_York). Each used a fresh synthetic H12 fixture and the same sequence. I1 and an unrelated I9 were already queued, with one admission charge each. There was capacity for one more invitation.

1. Take a SQLite backup of the service store while I1/v1 is open. At fixture tick 8, B’s authorized standing rule accepts I1. Observe `accept-I1`, order 1, one signed receipt and one commitment, `C1`. Keep the original signed bytes in B’s separate file.
2. In the lost-receipt branch, unlink B’s file. In both branches, stop all service processes, settle the WAL and replace the live database file at its original path with the pre-acceptance backup. Verify that its file hash matches the saved image. The newer service database is no longer available to the service.
3. Start each caller operation in a fresh process. At tick 10 the offer is still within its validity window, A has replacement authority and there is room for I2. A’s first status lookup precedes any privileged diagnostic. The restored H12 `coverage_complete` field stays at `1` throughout both branches. The observer records signed-receipt fingerprints and counters separately from what the caller can see. [Run procedure](D10_H13_Evidence/run_probe.py) · [Case-by-case observations](D10_H13_Evidence/results.json)

## 2. Can the service discover the missing decision?

| Service and restore | First decision reply to A | A’s eligible replacement attempt | What the observer saw |
| --- | --- | --- | --- |
| Archived H12, no observer warning | “Open as of this check.” | “Replaced.” | I1 closed as replaced, I2 opened, one replacement link appeared, and total queue entries and charges both rose from 2 to 3. The restored store had zero commitment rows despite the earlier C1. **Detection failed.** |
| H13, only the invitation store rolled back | “Outcome unknown.” | “Outcome unknown.” | The first call found a mismatch with the surviving generation-1 checkpoint. Both branches kept I1 and I9 queued, two charges, zero replacement links and zero restored commitment rows. The repeat acceptance and attempted new I3 admission were also held. **Detection and write blocking passed.** |
| H13, both the store and its checkpoint rolled back | “Open as of this check.” | “Replaced.” | The generation-0 checkpoint matched the old store. I2 and its charge appeared. **The service missed this rollback.** |

In H12 the observer had to tell the service that coverage was incomplete. The H13 prototype adds a second SQLite file outside the service backup. It records a generation, a pending-write marker, a digest of the application tables and a separate digest of the fields used to authorize disclosure. Each service operation consults this checkpoint. A mismatch establishes that the available state differs from the last recorded state. It gives the caller no decision or commitment reference. While held, A could still verify “Queued.” from the intact queue record and matching access data. An unrelated caller received “No result is available to this caller.” [Unmodified H12 control](D10_H13_Evidence/h12-control.json) · [H13 recovery service](D10_H13_Evidence/recovery_service.py) · [Checkpoint boundary controls](D10_H13_Evidence/witness-controls.json)

## 3. Receipt reconciliation and resumption

| Step | B’s original receipt retained | B’s original receipt lost |
| --- | --- | --- |
| Present evidence | An outsider presenting the receipt was denied. B presenting altered commitment data got “Outcome unknown.” Replacement remained blocked. | B’s external file was absent. Presenting no receipt returned “Outcome unknown.” |
| Reconcile | B presented the original signed receipt. The service returned **“Original decision recovered.”**, `accept-I1`, `C1`. The receipt fingerprint and the full recovered application-state digest matched the observed values immediately after the original acceptance. | The service had no verified evidence to reconstruct a decision. Its checkpoint continued to disagree with the restored store. |
| Repeat or restart | Repeating the same receipt returned “Original decision already present.” A fresh process then returned “Accepted on v1.” with S, order 1 and C1. The commitment count stayed at one. | Fresh processes again returned “Outcome unknown.” for replacement and for new admission. A’s decision query at tick 22, after offer expiry, still returned “Outcome unknown.” |
| Prove write behavior | Replacing I1 returned “Replacement did not take effect.” because I1 was already accepted. A separate authorized I3 admission returned **“Queued.”** Retrying it returned the original `queue-I3` without another charge. The final checkpoint matched the live store. | I2 and I3 were both absent. The final checkpoint still held writes. |

Recovery reinserted the original decision record and commitment reference in one transaction. The service verified the issuer, invitation, terms, accepting actor, valid tick, operation, order and C1, then compared the candidate state with the surviving checkpoint before committing. A supplementary control used a genuine signature from a competing copy of the same issuer history. Its acceptance at tick 9 was also timely and named C1. It returned “Outcome unknown.” and rolled back cleanly. The original tick-8 receipt then recovered C1. [Receipt verification control](D10_H13_Evidence/witness-controls.json)

## 4. Commitment counts and other effects

Counts below cover the whole fixture, including the unrelated I9. “Commitments” means rows visible in the current service store. The observer saw the historic commitment C1 before rollback in **both** branches.

| Observation point | Commitments | Decision receipts | Queued invitations | Admission charges | Replacement links |
| --- | ---: | ---: | --- | ---: | ---: |
| Immediately after original acceptance, both branches | 1 (C1) | 1 | I1, I9 | 2 | 0 |
| After old snapshot restored and blocked calls, both branches | 0 | 0 | I1, I9 | 2 | 0 |
| Original receipt reconciled, then replayed | 1 (C1) | 1 | I1, I9 | 2 | 0 |
| Separate I3 write admitted and retried after recovery | 1 (C1) | 1 | I1, I3, I9 | 3 | 0 |
| Receipt lost, after repeated writes were held and validity expired | 0 | 0 | I1, I9 | 2 | 0 |

No query, denied write, receipt repair or replay generated another commitment or admission charge. The fresh I3 admission added exactly one entry and charge and its eight ordinary invitation permission rows (20 → 28). Notifications, wake-ups, work starts, payments, data-grant effects and retry effects in the synthetic journal were zero in both branches. B’s Habitat state stayed asleep.

## 5. Verdict, evidence and filing

**33 of 33 H13 branch checks passed** on reef, comprising 19 with the receipt retained and 14 with it lost. The H12 control’s false-open result and the H13 shared-rollback limitation are recorded separately from that count. These results apply to one synthetic decision domain accessed through the H13 service, a quiescent offline restore, and the permission and resource conditions in the fixture. The checkpoint resides on the same VM. Independent-host recovery, concurrent restoration, a crash during checkpoint finalization, production authorization and real downstream effects remain unverified.

The raw records include the replies, process IDs, per-step counts, state digests, timestamps and source hashes. To replay on Linux, keep `D10_H13_Evidence` beside the archived `D10_H12_Evidence` directory. From the H13 directory run each command with a new output filename.

```sh
python3 -B h12_control.py new-h12-control.json
python3 -B run_probe.py new-results.json
python3 -B witness_controls.py new-witness-controls.json
```

H13 adds runtime evidence. No new architecture decision or rejection was recorded. The guide and register are H49, the integrated design is H47 §53, and the shared baseline is H18. [Guide](../00_Design_Guide.md) · [Decision register](../02_Decision_Register.md) · [Integrated design](../03_Integrated_Design.md) · [H12 predecessor](D10_Validation_Feasibility_and_Initial_Scope_H12.md)

**Actual local archive file**  
`E:\Reef\REEF_Design_Documents\Topic_Conclusions\D10_Validation_Feasibility_and_Initial_Scope_H13.md`
