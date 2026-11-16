# REEF D10/H23 | Killing the Windows witness on either side of SQLite commit

**Report dated 15 November 2026 · Live SSH run on reef · 67 of 67 guest cases and 189 of 189 guest assertions passed**

The restarted witness distinguished the two histories using the original reservation. When the witness died with its SQLite transaction open, the signed C1 decision and both audit entries disappeared together. Recovery found the original reservation still undecided, sealed it as aborted and released it. When the transaction had committed before the witness died, the signed receipt survived. Recovery wrote exactly one C1 to reef and blocked I1→I2. Both original callers had received the same reply, “External checkpoint unavailable.” [Guest replies and state changes](D10_H23_Evidence/run/results.json) · [Windows run record](D10_H23_Evidence/run/run-control.json)

## Test conditions and observations at the kill

Run `81f3378d9875ca59` used SSH as `reef-admin` on `reef-core-01` from 22:35:36 to 22:36:20 on 14 November (America/New_York). Each branch started with a fresh synthetic I1/v1 and I9. The original H20 guest worker sent the signed `accept-I1` decision request using its generation-0 reservation. The Windows witness used SQLite on the host’s NTFS volume. The controller saved the observations before forcibly terminating the witness process. [Fault hook](D10_H23_Evidence/witness_boundary.py) · [H20 witness source](D10_H20_Evidence/decision_witness.py)

| Required observation | Decision updated inside open transaction | Control after transaction commit |
| --- | --- | --- |
| Exact cut | The writer reached H20 line 205 after the decision update and both audit inserts. Its own SQL connection reported `in_transaction=true`, journal mode `delete` and synchronous setting `2` (FULL). It read back `committed`, the exact signed receipt, one successful request row and its paired decision-audit row. | The handler reached H20 line 228 with the successful transaction committed, just before sending the HTTP reply. |
| Independent Windows reader before termination | The same reservation was pending and `undecided`, with its expected receipt hash, no stored receipt and neither commit audit row. | The same reservation was pending and `committed`. The reader found the full signed receipt and both durable audit rows for event 41. |
| What reached reef | Windows PID 19716 had written **zero HTTP response bytes**, including headers. Reef PID 38004 saw `RemoteDisconnected` after 0.494 s, returned “External checkpoint unavailable.” and exited normally. | Windows PID 14116 had written **zero HTTP response bytes**. Reef PID 38707 saw `RemoteDisconnected` after 0.480 s, returned the same reply and exited normally. |
| State after death and on reopen | The original claim and base remained pending and undecided, with no signed receipt or durable successful commit request. Reef showed I1 open, zero commitments, zero receipts and its authenticated prepared marker. | The original claim and committed decision retained the identical signed receipt. Reef also showed I1 open with zero local commitments and receipts until recovery ran. |

Both Windows processes exited with code 1 after `TerminateProcess`. Both guest RPCs ended within their four-second timeout. Successor PIDs 14116 and 19004 reopened the same witness installation, database and port 54386 over the existing SSH tunnel. The claim fingerprint, operation, base generation, base and target digests, visibility digests and expected receipt hash matched across each restart. [Open-transaction observation](D10_H23_Evidence/run/before-witness-kill-undecided.json) · [Post-commit observation](D10_H23_Evidence/run/before-witness-kill-decided.json)

The open transaction provisionally assigned sequence 8 to its successful `decide_commit` request and decision audit. After restart, the first durable request numbered 8 was a `read` from the successor instance. Checking the branch, instance, operation and status confirmed that the interrupted commit left no durable success entry. The control’s original event 41 and matching decision audit survived termination. [Ordered Windows audit](D10_H23_Evidence/run/host-record.json)

## Pass criteria and actual replies

| Pass criterion | Open transaction lost | Committed control |
| --- | --- | --- |
| Hold while the witness is down | Diagnostics reported “external checkpoint unavailable”. Decision, delivery, outsider status, recovery, replacement, repeat acceptance and fresh I3 each returned “External checkpoint unavailable.” Guest state stayed at the base. | Same replies and state. |
| Hold after restart until the reservation is resolved | Diagnostics reported “write pending”. Decision status, replacement, repeat acceptance and fresh I3 returned “Outcome unknown.” Delivery returned “Queued.” for `queue-I1`. Outsider status and recovery returned “No result is available to this caller.” The guest receipt lookup found no receipt. | Same replies and state. |
| Reject a premature release | The older H18 recovery returned “Outcome unknown.” Windows rejected its base-state finish with HTTP 409 (event 18). | Windows rejected a base-state finish (event 52) and a competing abort using the original claim (event 53), both with HTTP 409. |
| Resolve the original acceptance | Authorized recovery read the explicitly undecided record. Windows sealed it as aborted (event 22) and then released the claim at generation 0 (event 23). Reef returned “Original acceptance did not commit.” for `accept-I1`. | Authorized recovery verified the external signed receipt, wrote the accepted I1, C1, receipt and committed marker, and matched the reserved target and visibility. Windows finished the original reservation at generation 1 (event 57). Reef returned “Original acceptance committed.” for `accept-I1` and C1. |
| Preserve the verdict on retry and resume writing | A delayed commit using the original claim and byte-matching receipt received HTTP 409 (event 25). Repeat recovery and acceptance returned the same noncommit reply. Status returned “Open as of this check.” Replacement and retry returned “Replaced.” for the same I2/v2. Final generation 1. | Repeat recovery and acceptance returned the original C1. Status returned “Accepted on v1.” I1→I2 returned “Replacement did not take effect.” Fresh I3 and retry both returned “Queued.” for `queue-I3`. Final generation 2. |

The first branch’s staged signed receipt had SHA-256 `41def9c1e3d6a863e765e1cc25545b43b364b3aab7c58b5a96c4f4ac3230ce45`. The final aborted record retained the expected hash and contained no receipt. Its delayed-commit probe reconstructed the signed bytes in an isolated in-memory copy. In the control, the request receipt, full signed receipt on Windows and verified receipt on reef all had SHA-256 `20d7a5a3c4d3a1e615caa63047eb71204aceb80878c412f31f621d7a55cb202a`. The signed fields bound issuer S, I1/v1, the standing rule, tick 8, order 1, `accept-I1` and C1. Independent SQLite readback matched all 72 request rows, 38 decision-audit rows and three witness starts to the export. [Witness database](D10_H23_Evidence/run/external-checkpoint.sqlite) · [Guest cases](D10_H23_Evidence/run_probe.py)

## Commitment counts and side effects

| Stage | Open transaction lost · commitments / receipts | Committed control · commitments / receipts | Admission charges / permission rows |
| --- | ---: | ---: | --- |
| After the missing reply and while offline | 0 / 0 | 0 / 0 | 2 / 20 in each |
| After recovery and repeat recovery | 0 / 0 | 1 / 1 | 2 / 20 in each |
| After the permitted write and retry | 0 / 0 | 1 / 1 | 3 / 30 after I2, 3 / 28 after I3 |

Only the separate I2 or I3 admission added a charge. The aborted branch ended with one I1→I2 replacement link. The committed control had zero replacement links. Notifications, wakes, work, payments, data grants and retry effects stayed at zero. B remained asleep. [Per-operation guest counts](D10_H23_Evidence/run/results.json)

## Scope and filing

H23 tests forced witness-process death with the Windows volume intact, the SSH tunnel running and the original guest journal available. H22’s earlier pre-write cut preceded the decision update. H23 observed the updated decision, signed receipt and both audit entries directly on the writing connection before the crash. To replay from Windows, keep the H12–H23 evidence directories together and run `python -B run_live.py USER@HOST NEW_OUTPUT_DIRECTORY` in the H23 evidence directory using working SSH authentication and the known reef host key. [H22 comparison](D10_Validation_Feasibility_and_Initial_Scope_H22.md) · [H23 SSH controller](D10_H23_Evidence/run_live.py)

The design guide H59, decision register H59 and integrated design H57 §63 index this result under shared baseline H18. [Design guide](../00_Design_Guide.md) · [Decision register](../02_Decision_Register.md) · [Integrated design](../03_Integrated_Design.md) · [Shared baseline](../01_Shared_Baseline.md)

**Actual local archive file**  
`E:\Reef\REEF_Design_Documents\Topic_Conclusions\D10_Validation_Feasibility_and_Initial_Scope_H23.md`
