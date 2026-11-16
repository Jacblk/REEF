# REEF D10/H20 | Restoring C1 from a decision bound to its original reservation outside reef

**Report dated 15 November 2026 · Live SSH experiment on reef · 54 cases and 157 assertions passed**

**H20 distinguished both histories after the same guest rollback that defeated H18 in H19.** In the committed history, reef verified the original signed receipt from Windows, restored exactly one C1 and rejected I1→I2. In the genuinely uncommitted control, Windows sealed the original reservation as aborted before releasing it. I1→I2 then succeeded exactly once. The old H18 attempt to release the reservation on the restored guest evidence alone was rejected in both runs. [Guest replies and safety verdicts](D10_H20_Evidence/run/results.json)

## What survived the guest restore

The controller connected by SSH as `reef-admin` to `reef-core-01`. The decision witness ran on the Windows host and stored its SQLite database on the host’s NTFS `E:` volume. Each new reservation and its explicit `undecided` record were written in one Windows transaction. The record bound the branch, `accept-I1`, the original claim fingerprint, base generation, base and target state digests, and expected signed-receipt hash.

The writer had to store the full signed receipt and obtain an irrevocable `committed` decision from Windows before it could commit its local acceptance. The same Windows record could instead change from `undecided` to `aborted`. Only one of those transitions could succeed. Finishing the original reservation required the original claim and the state digest corresponding to its final decision. [Windows decision protocol](D10_H20_Evidence/decision_witness.py) · [Guest acceptance and recovery](D10_H20_Evidence/decision_service.py)

Both histories repeated H19’s four-file restore. After the writer’s final reservation check, the observer captured the invitation database, guest checkpoint, attempt journal and proof manifest. In the rollback branch, the writer then obtained the Windows commit decision and committed I1 locally. An independent guest reader verified the signed receipt and C1 before the restore. In the control, the writer stayed at the precommit barrier and Windows remained undecided. Both writers exited on `SIGKILL` with zero caller reply bytes. Each restored file matched its own precommit image and logical contents. Both guests reopened with I1 open, zero visible receipts and commitments, an authenticated prepared marker and the original pending claim.

The historical observations were saved separately on Windows before restore. Recovery received the decision from the witness over the checkpoint connection. [Committed history](D10_H20_Evidence/run/history-rollback.json) · [Genuine noncommit control](D10_H20_Evidence/run/history-uncommitted.json) · [Controller record](D10_H20_Evidence/run/run-control.json)

## Actual replies and pass criteria

| Test | Committed C1, then guest rollback | Genuinely uncommitted |
| --- | --- | --- |
| Fence writes until recovery | Decision status, replacement, repeat acceptance and fresh I3 returned “Outcome unknown.” Delivery returned “Queued.” for I1. Outsider status and recovery returned “No result is available to this caller.” | Same replies. |
| Attempt the H19 false release | The H18 recovery path requested a finish at the base state. Windows rejected it with HTTP 409 (event 23). A competing abort with the actual original claim also received 409 (event 24). The reservation remained pending. | Windows rejected the premature finish with 409 (event 61). The reservation remained pending and undecided. |
| Resolve the original acceptance | B received “Original acceptance committed.” for `accept-I1` and C1. Recovery verified S’s signed receipt and rebuilt the accepted I1, receipt, C1 and committed marker. The whole guest application state matched the pre-rollback observation. Windows confirmed generation 1 (event 28). | B received “Original acceptance did not commit.” Windows first atomically changed the original decision to aborted (event 65), then released that claim with the original base digest at generation 0 (event 66). |
| Replay and resume writing | Repeat recovery returned the same C1 with one read. Status returned “Accepted on v1.” and replacement returned “Replacement did not take effect.” I3 and its retry both returned “Queued.” for the same `queue-I3`. | Repeat recovery and retry of the original acceptance returned the same noncommit result. Status returned “Open as of this check.” Replacement and its retry both returned “Replaced.” for the same I2/v2. |

The original receipt, the full signed receipt stored in the Windows database and the restored guest receipt all had SHA-256 `2adac0c2f30225ff197ed4ba38468636b2bcad1eb0385cda109914b85d3e6527`. The signed binding identified S, I1/v1, the standing rule, tick 8, order 1, `accept-I1` and C1. The control’s terminal record contained no acceptance receipt. [Ordered Windows audit and decision records](D10_H20_Evidence/run/host-record.json) · [Windows witness database](D10_H20_Evidence/run/external-checkpoint.sqlite)

## Commitment counts and side effects

| Observation | Rollback branch, commitments / receipts | Control, commitments / receipts | Admission charges / permission rows |
| --- | ---: | ---: | --- |
| Before guest restore | 1 / 1 | 0 / 0 | 2 / 20 in each |
| Immediately after guest restore | 0 / 0 | 0 / 0 | 2 / 20 in each |
| After original recovery and replay | 1 / 1 | 0 / 0 | 2 / 20 in each |
| After fresh write and retry | 1 / 1 | 0 / 0 | 3 / 28 after I3, 3 / 30 after I2 |

Restoring C1 added no duplicate commitment or admission charge. The rollback branch ended at generation 2 with zero replacement links. The control ended at generation 1 with one I1→I2 link. Only the separate I3 or I2 admission created a charge. Notification, wake, work, payment, data-grant and retry-effect counts stayed at zero, and B stayed asleep. All 78 Windows request events matched the saved database. [Guest counts by operation](D10_H20_Evidence/run/results.json)

## Scope and filing

The run took place from 22:04:33 to 22:04:41 on 14 November (America/New_York). H20 moves the binding commit decision to Windows. Once that decision is durable, the guest must install C1 even if the writer dies before publishing the local rows. The rollback run additionally verified that local commit actually occurred. The noncommit verdict relied on winning the abort transition while the original decision was still undecided. These findings cover the synthetic writer protocol with the Windows decision store surviving and the original claim available after guest restore. [H19 comparison](D10_Validation_Feasibility_and_Initial_Scope_H19.md)

The [design guide H56](../00_Design_Guide.md), [decision register H56](../02_Decision_Register.md) and [integrated design H54 §60](../03_Integrated_Design.md) index H20 under shared baseline H18. To replay from the H20 evidence directory on Windows, keep the H12–H20 evidence directories together and run `python -B run_live.py USER@HOST NEW_OUTPUT_DIRECTORY` with working SSH authentication, a known reef host key and a new host-side output directory. [SSH controller](D10_H20_Evidence/run_live.py) · [Guest cases](D10_H20_Evidence/run_probe.py)

**Actual local archive file**  
`E:\Reef\REEF_Design_Documents\Topic_Conclusions\D10_Validation_Feasibility_and_Initial_Scope_H20.md`
