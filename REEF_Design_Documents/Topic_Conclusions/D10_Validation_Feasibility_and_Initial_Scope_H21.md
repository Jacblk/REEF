# REEF D10/H21 | Killing the I1 writer before reef commits acceptance

**Report dated 15 November 2026 · Live SSH run on reef · 51 of 51 cases and 143 of 143 assertions passed**

When Windows had durably decided `accept-I1`, recovery used the original reservation and signed receipt to write C1 to reef for the first time. I1→I2 remained blocked. When the writer died immediately before sending that decision, recovery sealed the original reservation as aborted, released it and allowed one I1→I2 replacement. A delayed commit using the original claim and matching receipt received HTTP 409. [Actual replies, counts and assertions](D10_H21_Evidence/run/results.json)

## Test conditions and evidence at the kill

Run `1194ea7c50d23532` used SSH as `reef-admin` on `reef-core-01` (VMware, ext4). Each branch began with a separate synthetic I1/v1, I9, and an original generation-0 reservation for `accept-I1`. Both used the archived H20 acceptance and recovery code. The Windows decision witness stored its SQLite database on the host’s NTFS volume. The guest test ran from 22:18:54 to 22:19:01 on 14 November (America/New_York). [H20 protocol and comparison](D10_Validation_Feasibility_and_Initial_Scope_H20.md) · [Controller record and source hashes](D10_H21_Evidence/run/run-control.json)

| Required observation while the writer was alive | Windows had decided commit | Before the Windows decision write |
| --- | --- | --- |
| Exact next statement in the H20 writer | Line 114, `data.commit()`. The writer had received and validated the Windows decision. | Line 109, `decide_commit`. The final reservation recheck had passed and the RPC had yet to run. |
| Direct Windows database read | Original reservation pending, generation 0. Event 8 had committed the decision and stored the full signed receipt. | Original reservation pending, generation 0. Its explicit decision was `undecided`, with an expected receipt hash and no stored receipt. |
| Guest writer and independent reader | The open transaction contained accepted I1, C1 and one signed receipt. The reader saw open I1, zero commitments and zero receipts. | Same writer and reader observations. |
| Death and first durable guest state | PID 30662 exited with −9 and zero caller reply bytes. I1 remained open with zero commitments and receipts. | PID 31414 exited with −9 and zero caller reply bytes. I1 remained open with zero commitments and receipts. |

The controller saved the Windows database read and the guest observations before authorizing each signal. Only the original writer received `SIGKILL`. Fresh processes reopened the surviving guest files, acquired the released locks and verified the prepared marker. The logical digests of the application database, checkpoint, attempt journal and manifest matched their respective pre-kill observations. The Windows witness stayed online. [Decided branch before the kill](D10_H21_Evidence/run/before-kill-decided.json) · [Control before the kill](D10_H21_Evidence/run/before-kill-undecided.json) · [Observer and signal boundary](D10_H21_Evidence/kill_boundary.py)

## Pass criteria and actual replies

| Pass criterion | Windows had decided commit | Before the Windows decision write |
| --- | --- | --- |
| Hold writes until the original reservation is resolved | Decision status, I1→I2, repeat acceptance and fresh I3 each returned “Outcome unknown.” Diagnostics reported “write pending”. Delivery returned “Queued.” for `queue-I1`. Outsider status and recovery both returned “No result is available to this caller.” The guest receipt lookup returned `present=false`. | Same replies and zero C1. |
| Reject an unsupported release | The older H18 recovery returned “Outcome unknown.” Windows rejected its base-state finish with HTTP 409 (event 21) and rejected a competing abort with the original claim (event 22). | The same premature base-state finish received HTTP 409 (event 57). The original reservation remained pending and undecided. |
| Resolve the original operation before allowing later writes | Recovery PID 31183 returned “Original acceptance committed.” for `accept-I1`, C1. It verified the Windows receipt, wrote the accepted I1, C1, receipt and committed marker, and matched the reserved target and visibility digests. Windows finished at generation 1 (event 26). | Recovery PID 31921 returned “Original acceptance did not commit.” for `accept-I1`. Windows sealed the undecided record as aborted (event 61), then released the original claim at its base digest and generation 0 (event 62). |
| Preserve the decision on replay | Repeat recovery and acceptance both returned the original C1. Status returned “Accepted on v1.” Replacement returned “Replacement did not take effect.” | A separate client replayed the original claim and a byte-matching signed receipt reconstructed in an in-memory copy. Windows returned HTTP 409 (event 64). Repeat recovery and acceptance returned the same noncommit result. Status returned “Open as of this check.” |
| Resume permitted writes exactly once | I3 admission and retry both returned “Queued.” with the same `queue-I3`. Final checkpoint generation 2. | Replacement and retry both returned “Replaced.” with I2/v2. Final checkpoint generation 1. |

The decided branch’s staged receipt, receipt stored on Windows and receipt verified after guest recovery all had SHA-256 `b306b85808f66a995067f1040c183600601d96e4dba2b07157a093342847d63f`. Its signed fields identified S, I1/v1, the standing rule, tick 8, order 1, `accept-I1` and C1. The control ended with an aborted record and no stored acceptance receipt. Independent readback matched all 76 Windows request events and 42 associated decision-audit rows to the SQLite database. [Ordered Windows audit](D10_H21_Evidence/run/host-record.json) · [Windows decision database](D10_H21_Evidence/run/external-checkpoint.sqlite)

## Commitment counts and side effects

Counts below are from independent reads of committed guest rows. Admission charges and permission rows include the two initial invitations.

| Stage | Decided branch · commitments / receipts | Control · commitments / receipts | Admission charges / permission rows |
| --- | ---: | ---: | --- |
| Before the kill and on reopening | 0 / 0 | 0 / 0 | 2 / 20 in each |
| After original recovery and its retry | 1 / 1 | 0 / 0 | 2 / 20 in each |
| After the permitted write and its retry | 1 / 1 | 0 / 0 | 3 / 28 after I3, 3 / 30 after I2 |

Only the separate I3 or I2 admission added a charge. The decided branch ended with zero replacement links. The control had one I1→I2 link. Notifications, wakes, work, payments, data grants and retry effects stayed at zero. B remained asleep. [Per-operation before and after states](D10_H21_Evidence/run/results.json)

## Scope and filing

This run covers original-writer death and application-process restart with the bound Windows record and guest reservation journal available. Both kills preceded the guest acceptance commit. H20 separately tested recovery after an earlier guest commit and snapshot restore. To replay H21, keep the H12–H21 evidence directories together and run `python -B run_live.py USER@HOST NEW_OUTPUT_DIRECTORY` from the H21 evidence directory with working SSH authentication and the reef host key already trusted. [SSH controller](D10_H21_Evidence/run_live.py) · [Guest cases](D10_H21_Evidence/run_probe.py) · [Archived H20 guest service](D10_H20_Evidence/decision_service.py) · [Windows decision witness](D10_H20_Evidence/decision_witness.py)

The design guide H57, decision register H57 and integrated design H55 §61 index this result under shared baseline H18. [Design guide](../00_Design_Guide.md) · [Decision register](../02_Decision_Register.md) · [Integrated design](../03_Integrated_Design.md) · [Shared baseline](../01_Shared_Baseline.md)

**Actual local archive file**  
`E:\Reef\REEF_Design_Documents\Topic_Conclusions\D10_Validation_Feasibility_and_Initial_Scope_H21.md`
