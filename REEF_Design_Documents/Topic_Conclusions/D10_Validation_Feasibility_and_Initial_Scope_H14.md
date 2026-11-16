# REEF D10/H14 | Recovering I1/C1 with a checkpoint outside the reef VM

**Report dated 15 November 2026 · SSH runtime experiment · 46 of 46 checks passed**

After both in-VM databases were restored to before B accepted I1, the first ordinary query returned **“Outcome unknown.”** The Windows checkpoint still held generation 1 while both restored guest files described generation 0. The service blocked replacement. B’s original receipt restored exactly one C1, and a fresh I3 admission demonstrated that writes had resumed.

With the Windows witness process stopped, the same operations returned **“External checkpoint unavailable.”** Even B’s valid receipt left writes blocked. Reconnection exposed the mismatch again. Only reconciliation with the original receipt restored C1 and released the hold. [Guest replies and state observations](D10_H14_Evidence/run/results.json)

## 1. Where the checkpoint lived and what was rolled back

| Location | Runtime evidence |
| --- | --- |
| Guest | SSH as `reef-admin` (UID 1000) on `reef-core-01`. The guest reported VMware, ext4, kernel `7.0.0-43-generic`, Python 3.14.4 and SQLite 3.46.1. Its invitation store and its H13 checkpoint were separate SQLite files. |
| External checkpoint | A Python service on the Windows host `PC-20260808MZPC` wrote `external-checkpoint.sqlite` to its local NTFS `E:` volume (Windows drive type 3). The guest reached the service through loopback-only reverse SSH forwarding. The Windows database and its request log remain in the archive. |
| Original receipt | In each branch, B kept the original signed receipt in a separate fixture file outside the two guest database files being restored. The Windows checkpoint held state digests, access-related digests, a generation and write-reservation state. |
| Outage | The controller terminated and waited for Windows process 23104. It verified the listener was down at both ends of the 20:16:13–20:16:31 outage window on 14 November (America/New_York). The checkpoint file had the same SHA-256 before and after the outage. Process 24528 reopened the same file on the same port with the same witness identity. |

Each branch started from a fresh copy of the H12 invitation fixture. I1 and unrelated I9 were queued once each. A had authority and capacity to replace an open I1. The test backed up both guest databases, committed B’s acceptance at tick 8, saved the original receipt and verified generation 1 against Windows. It then closed the workers, settled the invitation store’s write-ahead log and replaced both files at their live paths with the pre-acceptance backups. Both restored file hashes matched their saved images. Later operations each ran in a fresh guest process. The observer supplied no rollback flag. [Controller record](D10_H14_Evidence/run/run-control.json) · [Windows checkpoint database](D10_H14_Evidence/run/external-checkpoint.sqlite) · [Windows audit export](D10_H14_Evidence/run/host-record.json)

## 2. Actual replies and pass criteria

| Check | Observed reply or state | Verdict |
| --- | --- | --- |
| First lookup with Windows reachable | A received “Outcome unknown.” before any diagnostic ran. The subsequent diagnostic reported “external checkpoint mismatch”, guest generation 0 and external generation 1. The parties’ access information still matched, and A’s delivery lookup returned “Queued.” | Pass |
| Block changes to stale history | A’s authorized I1→I2 replacement, B’s repeated acceptance and A’s new I3 admission each returned “Outcome unknown.” No I2, link, receipt, commitment or new charge appeared. | Pass |
| Require the original evidence | B’s altered receipt returned “Outcome unknown.” Replacement remained blocked. B’s original signed receipt returned “Original decision recovered.” with operation `accept-I1` and commitment `C1`. The entire guest application state and local checkpoint matched the values observed immediately after acceptance. | Pass |
| Replay and prove write resumption | Replaying the receipt returned “Original decision already present.” A fresh query returned “Accepted on v1.” with S, order 1 and C1. Replacement returned “Replacement did not take effect.” because I1 was already accepted. I3 returned “Queued.” and its retry returned the same `queue-I3`. | Pass |
| Repeat the double rollback with Windows unavailable | Status, replacement, repeat acceptance, fresh I3 admission and repair using the genuine receipt all returned “External checkpoint unavailable.” An unrelated reader received the same availability reply. A further replacement in a fresh process was also blocked. The diagnostic had no external generation or digest to report. | Pass |
| Reconnect to the same external database | Before presentation of any receipt, the first query again returned “Outcome unknown.” The service observed 0 locally and 1 externally. Replacement and I3 admission stayed blocked. An altered receipt failed. The original receipt recovered C1 once, and a separate I3 admission succeeded once. | Pass |

Repair verified S’s signed original operation, invitation, terms, accepting actor, validity, order and commitment reference. It reconstructed the missing rows inside a transaction and compared the candidate application state with the digest recorded on Windows. Repair brought the guest checkpoint back to generation 1. Only the distinct I3 admission advanced the external state to generation 2. [Guest service implementation](D10_H14_Evidence/external_service.py) · [Windows checkpoint implementation](D10_H14_Evidence/host_witness.py)

## 3. Commitment counts and side effects

These are totals for one branch at a time, including I9. Before rollback the observer had already verified C1 in each history. A zero in the restored store counts locally visible commitment rows at that moment.

| Observation point | Commitment rows / decision receipts | Queued IDs | Admission charges | Replacement links | Guest permission rows |
| --- | ---: | --- | ---: | ---: | ---: |
| Immediately after original acceptance, either branch | 1 (C1) / 1 | I1, I9 | 2 | 0 | 20 |
| Double rollback, followed by blocked calls with Windows online | 0 / 0 | I1, I9 | 2 | 0 | 20 |
| Witness stopped, including the valid-receipt repair attempt | 0 / 0 | I1, I9 | 2 | 0 | 20 |
| Witness restarted, before valid reconciliation | 0 / 0 | I1, I9 | 2 | 0 | 20 |
| After reconciliation and receipt replay, either branch | 1 (C1) / 1 | I1, I9 | 2 | 0 | 20 |
| After the separate I3 admission and retry, either branch | 1 (C1) / 1 | I1, I3, I9 | 3 | 0 | 28 |

The only extra charge and the eight additional permission rows belonged to the intentional I3 admission. No duplicate commitment, I2 or replacement link appeared. Notifications, wake-ups, work starts, payments, data-grant events and retry effects stayed at zero in the synthetic effect journal. B stayed asleep. Windows recorded 58 authenticated checkpoint operations across the two histories. Its audit includes reads and write reservations. No Windows audit event was recorded during the outage.

## 4. Evidence and limits

The completed SSH run took place from 20:16:10 to 20:16:34 on 14 November (America/New_York). It produced 8 setup and restore checks, 15 checks with Windows reachable, 8 during the outage and 15 after reconnection. The downloaded guest transcript’s SHA-256 matched the copy read on reef. An earlier setup attempt ended before any checkpoint registration or invitation test because Windows text-mode input appended a carriage return. The completed run used byte-preserving SSH input and a fresh per-run credential. [Guest transcript](D10_H14_Evidence/run/results.json) · [Setup attempt record](D10_H14_Evidence/setup-attempt.json)

H14 demonstrates detection of an **offline rollback of the two guest database files** while a checkpoint outside the VM survives. The external digest establishes that the guest’s view is stale. The signed receipt identifies which decision to restore. This run used the Windows host that houses the VM. Whole-host loss, rollback of the Windows checkpoint itself, hypervisor-level snapshots and a disconnection partway through a write remain untested. Invitation permissions and downstream effects were synthetic.

## 5. Filing and replay

The [design guide H50](../00_Design_Guide.md), [decision register H50](../02_Decision_Register.md) and [integrated design H48 §54](../03_Integrated_Design.md) index the experiment. Their predecessors are archived. Shared baseline H18 and totals B32/P58/Q34/R5 carry forward. H14 adds runtime evidence and introduces no new architecture decision. [H13 predecessor and double-rollback control](D10_Validation_Feasibility_and_Initial_Scope_H13.md)

To replay, keep the H12, H13 and H14 evidence directories side by side. On Windows, from the H14 evidence directory, run `python -B run_live.py USER@HOST NEW_OUTPUT_DIRECTORY` with working SSH authentication and the reef host key already known. The output directory must be new and located outside the guest. The controller starts and stops the Windows witness, runs each phase on reef and copies the results back. The archived run’s witness process has stopped. Its SQLite database is available for inspection. [Controller](D10_H14_Evidence/run_live.py) · [Guest test runner](D10_H14_Evidence/run_probe.py)

**Actual local archive file**  
`E:\Reef\REEF_Design_Documents\Topic_Conclusions\D10_Validation_Feasibility_and_Initial_Scope_H14.md`
