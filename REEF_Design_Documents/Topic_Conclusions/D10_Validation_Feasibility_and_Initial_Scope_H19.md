# REEF D10/H19 | A committed C1 erased by restoring the same reservation’s precommit snapshot

**Report dated 15 November 2026 · Live SSH experiment on reef · Rollback safety failed**

H18 could not distinguish the two histories. In one, I1 had committed and an independent reader had verified C1 and its signed receipt. In the other, the writer never reached commit. After restoring each guest to its own precommit snapshot, H18 returned **“Original acceptance did not commit.”** in both, released the original Windows reservation at generation 0, and allowed I1→I2. The verdict, release and replacement were incorrect in the first history and correct in the control. [Guest replies and safety verdicts](D10_H19_Evidence/run/results.json)

## What actually happened before restore

The controller connected by SSH as `reef-admin` to `reef-core-01`. Each independent fixture began with I1/v1 and unrelated I9 queued. The standing rule attempted `accept-I1` at tick 8. After the original writer’s successful final reservation check, it paused immediately before local commit. While it was paused, the observer backed up the invitation database, guest checkpoint and attempt journal using SQLite online backup, and copied the H18 proof manifest. Windows held the original reservation at generation 0 in each fixture.

| Independent observation | Committed, then rolled back | Genuinely uncommitted control |
| --- | --- | --- |
| Original writer | PID 22941 continued through local commit and paused before sending checkpoint confirmation. | PID 23859 stayed at the precommit instruction. |
| Guest evidence before restore | I1 accepted, one C1 and one signed decision receipt. The reader verified S’s signature and the binding to I1/v1, `accept-I1`, order 1, tick 8 and C1. The H18 marker authenticated as committed. | I1 open, zero commitments and zero decision receipts. The H18 marker authenticated as prepared. |
| External checkpoint at observation | One begin, zero finishes, original claim still pending. | One begin, zero finishes, original claim still pending. |

Windows saved and read back each historical observation on its own disk **before** authorizing restore. The verified signed receipt in the rollback branch had SHA-256 `49532abf13e58a0aedfb2ddbb91c97b8dbb4930a41f6adcbef37cb5f41a75ed1`. Its hash and the committed application state matched the original attempt journal. Both writers then exited on `SIGKILL` with zero caller reply bytes. An independent read after their deaths still showed one C1 in the first branch and zero in the control. The historical records remained outside the recovery service’s input paths. [Committed history on Windows](D10_H19_Evidence/run/history-rollback.json) · [Control history on Windows](D10_H19_Evidence/run/history-uncommitted.json)

## What H18 saw after restore

Both branches underwent the same offline restore. For each branch, all four installed file hashes and all four logical content hashes matched its own precommit capture. The attempt journal contained the original claim, its target and receipt hashes, and no completed-rollback record. The restored manifest authenticated the prepared marker. I1 was open with zero visible decision receipts and commitments. Direct Windows reads confirmed that the original claim survived the whole restore with zero finishes. [Snapshot and restore implementation](D10_H19_Evidence/snapshot.py) · [Controller record](D10_H19_Evidence/run/run-control.json)

| Test | Actual reply or state in both branches |
| --- | --- |
| First cold queries | Decision status returned “Outcome unknown.” Delivery returned “Queued.” for `queue-I1`. The diagnostic reported “write pending.” Outsider lookup and recovery returned “No result is available to this caller.” |
| Writes while the original reservation remained unresolved | Replacement, repeat acceptance and a fresh I3 admission each returned “Outcome unknown.” |
| Authorized recovery and replay | B received “Original acceptance did not commit.” for `accept-I1`. Recovery issued one read and one finish. Windows cleared the original reservation at generation 0 in event 22 (rollback) and event 52 (control). Replay issued one read and returned the same verdict. |
| Decision and replacement after release | Status returned “Open as of this check.” A retry of the original acceptance returned its noncommit result. A fresh replacement and its retry both returned “Replaced.” for I2/v2. Events 30 and 60 recorded the respective advances to generation 1. |

The verifier successfully authenticated the restored marker and reconstructed the expected target inside its verification savepoint. Those checks also succeeded on the genuine control. In the rollback history, restoration had removed the committed marker and signed receipt together. The external witness still held only the original pending reservation, so it had no record of the intervening local commit. [Unchanged H18 verifier](D10_H18_Evidence/proof_service.py) · [Windows audit](D10_H19_Evidence/run/host-record.json)

## Commitment counts and side effects

| Observation | Rollback branch, commitments / decision receipts | Control, commitments / decision receipts | Admission charges / permission rows / replacement links, per branch |
| --- | ---: | ---: | ---: |
| Just before restore | 1 / 1 | 0 / 0 | 2 / 20 / 0 |
| After restore, then after original recovery | 0 / 0 | 0 / 0 | 2 / 20 / 0 |
| After replacement and retry | 0 / 0 | 0 / 0 | 3 / 30 / 1 |

Each final store showed I1 replaced, I2/v2 open and I9 open. I2 added one admission charge and ten permission rows. No duplicate C1 appeared. The safety failure was the displacement of a previously committed acceptance. Recovery and retries added no charge. Notification, wake, work, payment, data-grant and retry-effect counts stayed at zero. B stayed asleep. [Guest counts by operation](D10_H19_Evidence/run/results.json) · [Archived Windows checkpoint](D10_H19_Evidence/run/external-checkpoint.sqlite)

## Scope and filing

The run spanned 21:41:40–21:41:49 on 14 November (America/New_York). All 48 observation cases and 132 assertions reproduced the two histories, and all 64 checkpoint events matched the Windows database. The experiment restored the guest service’s four persistent inputs while the same witness and SSH tunnel stayed online. It demonstrates the limit of H18’s intact-storage assumption under this same-reservation restore. [H18 predecessor](D10_Validation_Feasibility_and_Initial_Scope_H18.md)

The [design guide H55](../00_Design_Guide.md), [decision register H55](../02_Decision_Register.md) and [integrated design H53 §59](../03_Integrated_Design.md) index H19 under shared baseline H18. To replay from the H19 evidence directory on Windows, keep the H12–H19 evidence directories together and run `python -B run_live.py USER@HOST NEW_OUTPUT_DIRECTORY` with working SSH authentication, a known reef host key and a new host-side output directory. [SSH controller](D10_H19_Evidence/run_live.py) · [Guest test runner](D10_H19_Evidence/run_probe.py)

**Actual local archive file**  
`E:\Reef\REEF_Design_Documents\Topic_Conclusions\D10_Validation_Feasibility_and_Initial_Scope_H19.md`
