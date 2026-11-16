# REEF D10/H17 | Killing the I1 writer immediately before or after commit

**Report dated 15 November 2026 · SSH runtime experiment on reef · 44 cases, 119 assertions**

**Before local commit, the restarted service kept I1 safe but could neither give an authoritative outcome nor resume writes.** The observer saw an open I1 with zero decision receipts and zero commitments. The killed writer had left no durable record of completing a rollback. B’s two recovery calls returned “Outcome unknown.” and the external reservation stayed pending.

**After local commit, recovery confirmed the original C1 and writes resumed.** B’s recovery used the existing reservation and signed decision receipt. I1→I2 did not take effect, and a fresh I3 admission succeeded exactly once. All 44 observation cases passed, including the checks that reproduced the precommit recovery limitation. [Guest replies, process exits and state observations](D10_H17_Evidence/run/results.json)

## What was killed and what survived

At 21:10:44–21:10:50 on 14 November (America/New_York), two independent H12 fixtures ran on `reef-core-01` via SSH as `reef-admin`. Each started with I1/v1 and unrelated I9 queued, two admission charges, and B asleep. At tick 8, the standing rule attempted `accept-I1` on B’s behalf. The guest used ext4, Python 3.14.4 and SQLite 3.46.1. The Windows checkpoint database stayed on the host’s NTFS `E:` volume. The same witness process and SSH tunnel were reachable before and after both kills.

| Evidence at the barrier | Before local commit | After local commit, before Windows confirmation |
| --- | --- | --- |
| Original guest worker | PID 15975. Its final reservation read and validation had succeeded. The SQL transaction was open and the writer was paused at the original `data.commit()` line. | PID 16443. The writer had returned from local commit and was paused before sending `finish`. |
| Independent guest reader | I1 open, no decision receipt, no C1. | I1 accepted, one decision receipt and one C1. |
| Direct Windows observation | Generation 0, one reservation, zero finishes. | Generation 0, one reservation, zero finishes. |
| Termination | The guest supervisor sent signal 9 to its own paused child. Exit status −9, zero caller reply bytes. | Same signal, exit status and zero reply bytes. |

Each later application call opened the surviving files in a fresh process. All three guest databases passed SQLite `quick_check`. An independent observer acquired the checkpoint and domain write locks, then rolled back its own empty transactions. The original attempt journal still held the reservation in both branches. The service received no signal record or test-harness verdict as recovery evidence. [Controller and host observations](D10_H17_Evidence/run/run-control.json) · [Guest test runner](D10_H17_Evidence/run_probe.py)

## Actual replies and capability verdicts

| Test | Kill before commit | Kill after commit |
| --- | --- | --- |
| First decision and delivery queries after restart | Decision “Outcome unknown.” Delivery “Queued.” for `queue-I1`. | Same replies. |
| Access and write fencing before recovery | Outsider lookup and recovery returned “No result is available to this caller.” Authorized replacement, repeat acceptance and I3 admission returned “Outcome unknown.” | Same replies. |
| Can B resolve the original attempt? | **No in the observed attempts.** Two fresh recovery workers each read Windows and returned “Outcome unknown.” Neither issued a finish. | **Yes.** One read and one finish confirmed generation 1. B received “Original acceptance committed.” for `accept-I1` and C1. Repeat recovery used one read and returned the same result. |
| Can replacement displace the original? | **Blocked.** After both recovery attempts, status, replacement and repeat acceptance still returned “Outcome unknown.” | **Blocked.** Status returned “Accepted on v1.” with S, order 1 and C1. Replacement returned “Replacement did not take effect.” Repeat acceptance returned the original C1. |
| Can independent writes resume? | **No in this run.** I3 and its retry returned “Outcome unknown.” Windows ended at generation 0, pending, with one begin and zero finishes. | **Yes.** I3 and its retry returned “Queued.” for the same `queue-I3`. Windows and the guest ended at generation 2 with matching digests. |

In the precommit branch the recovery code requires the base state **and** a durable rollback-completion record to declare an abort. The base state survived, but the marker was absent. In the postcommit branch the target state and S’s signed receipt survived. The receipt bound I1/v1, the standing rule, tick 8, order 1 and C1 to `accept-I1`. Windows audit event 43 confirmed that reservation. [Recovery implementation](D10_H15_Evidence/pending_service.py) · [Ordered Windows audit](D10_H17_Evidence/run/host-record.json)

## Commitment counts and side effects

Counts are per branch and include I9. There were zero replacement links throughout.

| Observation | Decision receipts / commitments | Admission charges | Permission rows |
| --- | ---: | ---: | ---: |
| Precommit kill, immediately after death and after all retries | 0 / 0 | 2 | 20 |
| Postcommit kill, immediately after death and after recovery and replay | 1 / 1 | 2 | 20 |
| Postcommit branch, after I3 and its retry | 1 / 1 | 3 | 28 |

Only the new I3 admission added a charge and eight permission rows. No I2 or duplicate C1 appeared. All observed notification, wake, work, payment, data-grant and retry-effect counts were zero. B stayed asleep. Windows recorded 57 checkpoint requests, including same-generation reservation traffic for operations that left business state unchanged. [Guest observations](D10_H17_Evidence/run/results.json) · [Archived Windows database](D10_H17_Evidence/run/external-checkpoint.sqlite)

## Scope and filing

This run exercised process death with intact storage, a reachable external witness and the existing H15 recovery rules. In H16’s corresponding precommit link cut, the writer survived long enough to commit. Here the writer died before that instruction. Whether a different durable proof can safely release a precommit reservation remains open. [H16 comparison](D10_Validation_Feasibility_and_Initial_Scope_H16.md)

The [design guide H53](../00_Design_Guide.md), [decision register H53](../02_Decision_Register.md) and [integrated design H51 §57](../03_Integrated_Design.md) index H17 under shared baseline H18. To replay from the H17 evidence directory on Windows, keep H12–H17 alongside each other and run `python -B run_live.py USER@HOST NEW_OUTPUT_DIRECTORY` with working SSH authentication, a known reef host key and a new host-side output directory. [Windows controller](D10_H17_Evidence/run_live.py)

**Actual local archive file**  
`E:\Reef\REEF_Design_Documents\Topic_Conclusions\D10_Validation_Feasibility_and_Initial_Scope_H17.md`
