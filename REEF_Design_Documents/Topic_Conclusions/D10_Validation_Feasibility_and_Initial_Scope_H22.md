# REEF D10/H22 | Killing the Windows witness before it answers reef

**Report dated 15 November 2026 · Live SSH run on reef · 67 of 67 cases and 189 of 189 assertions passed**

Both original I1 callers received “External checkpoint unavailable.” and left reef with zero commitments. After the Windows witness restarted, recovery used the original reservation to distinguish the two outcomes. A durable commit produced exactly one C1 and prevented I1→I2. An interrupted decision write left an explicit undecided record that recovery could seal as aborted. Replacement then succeeded once. [Actual guest replies and per-operation state](D10_H22_Evidence/run/results.json)

## Test conditions and evidence at termination

The controller connected by SSH as `reef-admin` to `reef-core-01`. Each branch started with its own synthetic I1/v1 and I9 on the guest’s ext4 filesystem. The original H20 acceptance worker submitted `decide_commit` for `accept-I1` after the final check of its generation-0 reservation. Windows stored the witness database outside the VM on its NTFS volume. The controller forcibly terminated the Windows process with `TerminateProcess` while the original reef worker was waiting on that RPC. Guest run `a3415607e9f5ed1d` took place from 22:28:31 to 22:29:15 on 14 November (America/New_York). [SSH run record](D10_H22_Evidence/run/run-control.json) · [Windows fault hook](D10_H22_Evidence/witness_boundary.py) · [H20 witness source](D10_H20_Evidence/decision_witness.py)

| Evidence | Kill after durable commit, before reply | Kill before decision write |
| --- | --- | --- |
| Where the actual request stopped | The H20 request transaction had committed. The handler held a successful result and had reached line 228, just before sending the HTTP reply. | The handler had received the signed request and validated its claim, receipt hash and base. It stopped at line 144, before executing the decision update. |
| Independent Windows database read while paused | The original claim was pending at generation 0. The decision was `committed`, the full signed C1 receipt was present, and audit event 8 recorded a successful `decide_commit`. | The original claim was pending at generation 0. The decision was `undecided`, with the expected receipt hash, no stored signed receipt and zero `decide_commit` audit rows. The live handler marker independently establishes request arrival. |
| Witness and original caller | Windows PID 26292 exited with code 1 after forced termination. It had written **0 HTTP response bytes**, including headers. Reef PID 34302 saw `RemoteDisconnected` after 0.446 seconds, returned “External checkpoint unavailable.” and exited normally. | Windows PID 24492 exited with code 1 after forced termination. It had written **0 HTTP response bytes**. Reef PID 35006 saw `RemoteDisconnected` after 0.448 seconds, returned the same reply and exited normally. |
| What survived | Independent guest reads before termination and after the original caller returned showed open I1, zero commitments and receipts, the authenticated prepared marker and the original journal claim. The Windows decision remained `committed` while the listener was down and on reopening. | Same guest observations. The Windows decision remained `undecided` while the listener was down and on reopening. |

The guest RPC timeout was four seconds. Neither original request timed out. Windows measured 0.440 and 0.445 seconds respectively between the handler marker and the kill request. The two successor processes (PIDs 24492 and 23004) reopened the same database and witness installation on port 49835 through the existing SSH tunnel. Each readback found the original claim and matching base, target, visibility and expected receipt digests before recovery ran. [Decided branch at the kill](D10_H22_Evidence/run/before-witness-kill-decided.json) · [Control at the kill](D10_H22_Evidence/run/before-witness-kill-undecided.json)

## Pass criteria and actual replies

| Pass criterion | Kill after durable commit | Kill before decision write |
| --- | --- | --- |
| Hold writes while the witness is down | Diagnostics reported a hold for “external checkpoint unavailable”. Decision, delivery, outsider status, recovery, replacement, another acceptance and fresh I3 all returned “External checkpoint unavailable.” Guest state stayed at the base. | Same replies and state. |
| Resume reads on restart and hold writes until the original outcome is resolved | Diagnostics reported “write pending”. Decision status, replacement, another acceptance and fresh I3 returned “Outcome unknown.” Delivery returned “Queued.” for `queue-I1`. Outsider status and recovery returned “No result is available to this caller.” The local receipt lookup found no receipt. | Same replies and state. |
| Refuse premature release | Windows rejected the H18 request to finish at the base with HTTP 409 (event 19). It also rejected an abort using the original claim (event 20). | Windows rejected the premature base finish with HTTP 409 (event 53), leaving the original reservation pending. |
| Resolve only the original reservation | Authorized recovery returned “Original acceptance committed.” for `accept-I1` and C1. It verified the Windows receipt, wrote C1 to reef for the first time, and matched the reserved target and visibility digests. Windows finished at generation 1 (event 24). | Authorized recovery returned “Original acceptance did not commit.” Windows first changed the original decision from `undecided` to `aborted` (event 57), then released its claim at the base digest and generation 0 (event 58). |
| Preserve the verdict on replay and resume permitted writes | Repeat recovery and repeat acceptance returned C1. Status returned “Accepted on v1.” I1→I2 returned “Replacement did not take effect.” I3 and its retry returned “Queued.” with the same `queue-I3`. Final generation 2. | A delayed commit probe using the original claim and byte-matching signed receipt received HTTP 409 (event 60). Repeat recovery and acceptance returned the original noncommit result. Status returned “Open as of this check.” Replacement and retry returned “Replaced.” for the same I2/v2. Final generation 1. |

The signed receipt bound issuer S, I1/v1, the standing rule, tick 8, order 1, `accept-I1` and C1. The receipt in the interrupted request, the full signed receipt in the Windows database and the verified receipt on reef after recovery shared SHA-256 `ad3140586cb297adfe6438df81e23d0794efd64aee23e198010c652d2564e082`. The control’s final record had no stored receipt. Its delayed commit probe reconstructed the original signed bytes in an isolated in-memory copy. Independent readback matched the 72 Windows request rows, 38 associated decision-audit rows and three witness starts to the saved SQLite database. [Ordered Windows audit](D10_H22_Evidence/run/host-record.json) · [Windows decision database](D10_H22_Evidence/run/external-checkpoint.sqlite)

## Commitment counts and side effects

| Stage | Decided branch · commitments / receipts | Control · commitments / receipts | Admission charges / permission rows |
| --- | ---: | ---: | --- |
| After the lost reply and while the witness was offline | 0 / 0 | 0 / 0 | 2 / 20 in each |
| After recovery and repeat recovery | 1 / 1 | 0 / 0 | 2 / 20 in each |
| After the permitted write and retry | 1 / 1 | 0 / 0 | 3 / 28 after I3, 3 / 30 after I2 |

Only the separate I3 or I2 admission incurred a charge. The decided branch had zero replacement links. The control had one I1→I2 link. Notifications, wakes, work, payments, data grants and retry effects stayed at zero, and B remained asleep. [Guest counts before and after each operation](D10_H22_Evidence/run/results.json)

## Scope and filing

This result covers abrupt Windows witness-process death with its database intact, the SSH tunnel running and the guest’s original reservation journal available. H21 covered death of the guest writer. To replay H22 from Windows, keep the H12–H22 evidence directories together and run `python -B run_live.py USER@HOST NEW_OUTPUT_DIRECTORY` in the H22 evidence directory using working SSH authentication and the known reef host key. [H21 comparison](D10_Validation_Feasibility_and_Initial_Scope_H21.md) · [SSH controller](D10_H22_Evidence/run_live.py) · [Guest cases](D10_H22_Evidence/run_probe.py)

The design guide H58, decision register H58 and integrated design H56 §62 index the result under shared baseline H18. [Design guide](../00_Design_Guide.md) · [Decision register](../02_Decision_Register.md) · [Integrated design](../03_Integrated_Design.md) · [Shared baseline](../01_Shared_Baseline.md)

**Actual local archive file**  
`E:\Reef\REEF_Design_Documents\Topic_Conclusions\D10_Validation_Feasibility_and_Initial_Scope_H22.md`
