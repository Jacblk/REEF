# REEF D10/H15 | Recovering I1/C1 after a disconnect with the external checkpoint pending

**Report dated 15 November 2026 · Live SSH experiment on reef · 54 of 54 cases passed, covering 120 assertions**

Both interrupted acceptance calls returned **“External checkpoint unavailable.”** After reconnection, the H15 service kept replacement blocked until it could resolve the original `accept-I1` attempt. In the post-commit run it verified the existing C1 and kept I1 accepted. In the precommit control it verified the writer’s rollback, then allowed a fresh I1→I2 replacement. Recovery and retries created **zero additional commitments**. [Guest replies and state observations](D10_H15_Evidence/run/results.json)

## Test conditions and cut points

The controller connected by SSH as `reef-admin` to `reef-core-01`, a VMware guest using ext4, Python 3.14.4 and SQLite 3.46.1. Each branch started from its own H12 fixture with I1/v1 and unrelated I9 queued, two admission charges and no commitments. At tick 8 the standing rule attempted acceptance on B’s behalf. A could replace an open I1, and B could reconcile the original attempt. The H14 checkpoint service ran on the Windows host `PC-20260808MZPC` and stored its database on the host’s NTFS `E:` volume.

| Point verified before disconnection | Post-commit run | Precommit control |
| --- | --- | --- |
| Windows checkpoint, read directly on the host | Generation 0, reservation pending, one begin and zero finishes | Same |
| Independent guest reader while original writer was paused | I1 accepted, one signed decision receipt, one C1 | I1 open, zero visible decision receipts or commitments. The writer had staged its rows inside its transaction. |
| Next operation on the interrupted path | Confirm the committed decision with Windows | Recheck the reservation before local commit |

For each cut, the controller terminated the dedicated SSH checkpoint tunnel. It verified the guest forwarding port was down and the Windows listener was still up before releasing the writer. A separate management SSH connection recorded the replies. The original worker exited in both branches. Windows retained the same pending reservation and request counts through settlement. A fresh tunnel reconnected the guest to the same Windows witness process and database. Guest observations ran from 20:42:56 to 20:43:03 on 14 November (America/New_York). [Cut observations and controller record](D10_H15_Evidence/run/run-control.json) · [Windows audit export](D10_H15_Evidence/run/host-record.json)

## Actual replies against the pass criteria

| Pass criterion | Actual observation | Verdict |
| --- | --- | --- |
| Report link loss without claiming a decision | In both branches, the interrupted writer, status lookup, replacement and recovery each returned “External checkpoint unavailable.” | Pass |
| Fence writes after reconnect while the original attempt is unresolved | H15 status, I1→I2 replacement and fresh I3 admission returned “Outcome unknown.” Unauthorized recovery returned “No result is available to this caller.” Windows remained pending at generation 0. | Pass |
| Require evidence tied to this reservation | With the attempt journal withheld, recovery and replacement returned “Outcome unknown.” in both branches. In the precommit branch, retaining the reservation and withholding only the rollback-completion record gave the same answers. Neither control cleared the reservation. | Pass |
| Identify the committed decision and preserve it | B’s recovery returned “Original acceptance committed.” with `accept-I1` and C1. Windows confirmed generation 1. Repeated recovery gave the same answer. A fresh query returned “Accepted on v1.” with S, order 1 and C1. I1→I2 returned “Replacement did not take effect.” | Pass |
| Identify a proven precommit abort | B’s recovery returned “Original acceptance did not commit.” for `accept-I1` and cleared the reservation at generation 0. Repeating recovery gave the same answer. A fresh query returned “Open as of this check.” | Pass |
| Demonstrate resumed writes and safe retries | Post-commit, I3 returned “Queued.” twice with the same `queue-I3`. Precommit, a fresh authorized I1→I2 returned “Replaced.” twice with the same I2/v2. Each branch recorded a single new admission. | Pass |

On these same pending reservations, the H14 ordinary lookup returned “No result is available to this caller.” Its replacement and stored-receipt recovery paths returned “Outcome unknown.” H15 adds a guest attempt journal that binds the original operation and reservation to the expected state. Recovery excludes the original writer. To confirm acceptance, it matches the committed state, C1 and S’s signed receipt. To confirm abort, it requires the original base state, an open I1, no decision or commitment rows, and a durable record that the writer rolled back. [H15 service](D10_H15_Evidence/pending_service.py) · [Guest test runner](D10_H15_Evidence/run_probe.py)

## Commitment counts and side effects

Counts include I9. The two histories are independent.

| Branch and observation | Commitments / decision receipts | Charges | Permission rows | Replacement links | Windows generation |
| --- | ---: | ---: | ---: | ---: | --- |
| Post-commit, at cut | 1 / 1 | 2 | 20 | 0 | 0, pending |
| Post-commit, after recovery and replay | 1 / 1 | 2 | 20 | 0 | 1 |
| Post-commit, after I3 and retry | 1 / 1 | 3 | 28 | 0 | 2 |
| Precommit, at cut | 0 / 0 | 2 | 20 | 0 | 0, pending |
| Precommit, after recovery and replay | 0 / 0 | 2 | 20 | 0 | 0 |
| Precommit, after I1→I2 and retry | 0 / 0 | 3 | 30 | 1 | 1 |

The extra charge and permission rows in each final state belonged to its fresh admission. Notifications, wakes, work starts, payments, data-grant events and retry effects stayed at zero throughout. B stayed asleep. The final guest digests and generations matched Windows in both branches. The witness recorded 64 checkpoint requests, including reservation traffic for retries that left business state unchanged. [Guest transcript](D10_H15_Evidence/run/results.json) · [Archived external checkpoint](D10_H15_Evidence/run/external-checkpoint.sqlite)

## Scope, filing and replay

The 26 post-commit cases and 28 precommit cases cover these two cut points in the synthetic service, with an intact guest journal available for recovery and all writers using the same serialization gate. A cut after a successful final reservation recheck but before local commit, or the loss of a reply after Windows has persisted confirmation, remains untested. H14 separately covers guest storage rollback. [H14 conclusion](D10_Validation_Feasibility_and_Initial_Scope_H14.md)

The [design guide H51](../00_Design_Guide.md), [decision register H51](../02_Decision_Register.md) and [integrated design H49 §55](../03_Integrated_Design.md) index this conclusion. The shared baseline remains H18. To replay on Windows, keep the H12–H15 evidence directories together, use working SSH authentication and a known reef host key, and run `python -B run_live.py USER@HOST NEW_OUTPUT_DIRECTORY` from the H15 evidence directory. Choose a new host-side output directory. [Windows controller](D10_H15_Evidence/run_live.py)

**Actual local archive file**  
`E:\Reef\REEF_Design_Documents\Topic_Conclusions\D10_Validation_Feasibility_and_Initial_Scope_H15.md`
