# REEF D10/H26 | Killing the Windows witness during hot-journal playback

**15 November 2026 · Live SSH run on reef · 66 of 66 guest cases and 184 of 184 guest assertions passed**

At both requested recovery boundaries the rollback journal survived termination. The next uninstrumented witness reopened the original reservation as `undecided`, with no stored C1 receipt and no durable original commit audit. Reef established “Original acceptance did not commit.”, sealed an abort, released the original claim at generation 0, rejected a delayed original commit with HTTP 409, and allowed exactly one I1→I2 replacement. A successful database sync did not change that result while the journal remained present. [Independent validation](D10_H26_Evidence/run/verification.json) · [Guest replies and counts](D10_H26_Evidence/run/results.json) · [Windows run record](D10_H26_Evidence/run/run-control.json)

## Test conditions and physical evidence

Run `e5f8d020cb05aa5b` used SSH as `reef-admin` on `reef-core-01` from 00:08:12 to 00:09:00 America/New_York. Each branch used a fresh synthetic I1/v1, the standing acceptance rule and its own generation-0 reservation for `accept-I1`. Windows CPython used SQLite 3.50.4 on the NTFS host volume with `journal_mode=delete` and `synchronous=FULL`.

Each branch first reproduced H24's native pre-deletion scene: the main database contained the signed C1 decision and its audit, while the rollback journal retained the original pages. The original H24 writer was killed before native journal deletion. H26 then restarted that actual database with a per-file SQLite I/O interceptor, killed the recovery witness at the selected playback boundary, and finally started an uninstrumented H20 witness on the same installation, database and port. All forensic SQL opens used disposable copies; the final witness made the first SQL open of the actual database after the second termination. [H26 replay interceptor](D10_H26_Evidence/replay_vfs.py) · [Recovery barrier](D10_H26_Evidence/replay_boundary.py) · [SSH controller](D10_H26_Evidence/run_live.py)

| Observation | Last page replayed, database not synced | Database synced, journal not deleted |
| --- | --- | --- |
| H24 source scene | The 53,248-byte main file contained committed C1; the 16,928-byte journal was present. Journal pages were 10, 7, 13 and 1. | The 73,728-byte main file contained committed C1; the 16,928-byte journal was present. Journal pages were 10, 16, 13 and 1. |
| Original caller and first termination | Windows PID 1184 sent zero response bytes. Reef writer PID 49672 saw `RemoteDisconnected` after 0.459933 s and returned “External checkpoint unavailable.” The witness exited with code 1. | Windows PID 5316 sent zero response bytes. Reef writer PID 50376 saw `RemoteDisconnected` after 0.472675 s and returned the same reply. The witness exited with code 1. |
| Native replay before the second termination | Four successful 4,096-byte writes restored pages 10, 7, 13 and 1 in journal order. The last write restored page 1 at offset 0. No native main-database sync had occurred. | Four successful 4,096-byte writes restored pages 10, 16, 13 and 1 in journal order, ending with page 1 at offset 0. One native main sync with flags 2 returned `SQLITE_OK` (0). |
| Main file and journal at the second termination | Main SHA-256 `60c09d93187349c4708ce411ff45f8ff2020fa0e380a45b6e827114f833fdcf2` exactly matched the independently reconstructed journal preimage. The journal remained byte-identical to the H24 capture. | Main SHA-256 `90b63d79ee0d5f4d71b8605b185c68a2c27c95322fcbba169562c14635d346ba` exactly matched the independently reconstructed preimage. The journal remained present and byte-identical to the H24 capture. Native journal deletion had not been called. |
| Second termination and final restart | Replay PID 10008 was killed before initialization completed or the HTTP server became ready; exit code 1. Uninstrumented PID 8668 reopened the original claim as `undecided`, with no stored receipt. | Replay PID 23276 was killed at the same startup stage; exit code 1. Uninstrumented PID 6800 reopened the original claim as `undecided`, with no stored receipt. |

The replayed bytes, not merely the callback name, established the last-page boundary. Every native write buffer matched the corresponding journal page, and the complete main file matched H24's manual rollback reconstruction. Raw main-file and journal hashes were unchanged between each second termination and its capture. The journal was absent only after the final successful restart. [Pre-sync H24 source](D10_H26_Evidence/run/h24-source-analysis-unsynced.json) · [Pre-sync replay capture](D10_H26_Evidence/run/before-replay-kill-unsynced.json) · [Post-sync H24 source](D10_H26_Evidence/run/h24-source-analysis-synced.json) · [Post-sync replay capture](D10_H26_Evidence/run/before-replay-kill-synced.json)

The archived images retain both source scenes and both replay-death scenes. [Pre-sync source ZIP](D10_H26_Evidence/run/h24-images-unsynced.zip) · [Pre-sync replay ZIP](D10_H26_Evidence/run/replay-images-unsynced.zip) · [Post-sync source ZIP](D10_H26_Evidence/run/h24-images-synced.zip) · [Post-sync replay ZIP](D10_H26_Evidence/run/replay-images-synced.zip)

## Pass criteria and actual replies

| Pass criterion | Pre-sync termination | Post-sync, pre-deletion termination |
| --- | --- | --- |
| Hold requests during the original witness outage | Diagnostics reported “external checkpoint unavailable”. Decision, delivery, outsider status, recovery, replacement, repeat acceptance and fresh I3 each returned “External checkpoint unavailable.” Guest state stayed at the base. | Same replies and state. |
| Fence writes after the second restart | Diagnostics reported “write pending”. Decision status, replacement, repeat acceptance and fresh I3 returned “Outcome unknown.” Delivery returned “Queued.” for `queue-I1`. Outsider status and recovery returned “No result is available to this caller.” No guest receipt was present. | Same replies and state. |
| Refuse unsupported release | The older base-state finish received HTTP 409 at event 18. | The older base-state finish received HTTP 409 at event 51. |
| Establish noncommit under the original reservation | Recovery read `undecided`; `decide_abort` succeeded at event 22 and the base-generation finish succeeded at event 23. Reef returned “Original acceptance did not commit.” for `accept-I1`. | `decide_abort` succeeded at event 55 and the base-generation finish succeeded at event 56. Reef returned the same noncommit reply. |
| Fence a late decision and restore writing | The delayed original `decide_commit` received HTTP 409 at event 25. Repeat recovery and original acceptance returned the same noncommit result. Status returned “Open as of this check.” Replacement and retry each returned “Replaced.” for I1/v1→I2/v2. | The delayed original commit received HTTP 409 at event 58. All retry and replacement replies matched the pre-sync branch. Final generation was 1 in both branches. |

The final Windows audit held 70 request rows and 38 decision-audit rows. Both original decisions ended `aborted` with no stored receipt. Four start records belonged to the source and final witnesses; neither killed replay instance produced a start record. The original H24 `decide_commit` audit was absent after each second restart and remained absent at the end. [Ordered Windows audit](D10_H26_Evidence/run/host-record.json) · [Final witness database](D10_H26_Evidence/run/external-checkpoint.sqlite)

## Commitment counts and side effects

| Stage | Pre-sync · commitments / receipts | Post-sync · commitments / receipts | Admission charges / permission rows |
| --- | ---: | ---: | ---: |
| After the original missing reply and while offline | 0 / 0 | 0 / 0 | 2 / 20 in each |
| After the second restart and before resolution | 0 / 0 | 0 / 0 | 2 / 20 in each |
| After recovery and repeat recovery | 0 / 0 | 0 / 0 | 2 / 20 in each |
| After replacement and its retry | 0 / 0 | 0 / 0 | 3 / 30 in each |

Each branch ended with one I1→I2 link, no C1 commitment and no decision receipt. Only I2 admission added a charge; recovery and retries added none. Notifications, wakes, work, payments, data grants and retry effects stayed at zero. B remained asleep. The final SQLite integrity check returned `ok`. No H26 guest worker, Windows witness or remote scratch directory remained after the run.

## Scope, decisions and filing

H26 establishes forced witness-process recovery with the Windows OS, NTFS volume and SSH tunnel running. It does not establish power-loss durability. A native sync return of 0 is the observed operating-system boundary, not independent proof that media survived a power cut. The result also assumes intact guest storage, the original attempt journal and acceptance writers using the tested protocol. H24 shows the contrasting outcome after journal deletion; H26 does not extend noncommit beyond the surviving-journal boundary.

No new architecture decision was confirmed. Shared baseline H18 and totals B32/P58/Q34/R5 remain unchanged. The user named this round D10/H26. The available local topic archive ended at H24 and contained no D10/H25 findings package, so H26 records a direct H24 basis and invents no H25 result. The design guide H61, decision register H61 and integrated design H59 §65 index this result.

To replay on the tested Windows CPython and SQLite build, keep the H12–H24 and H26 evidence directories together and run `python -B run_live.py USER@HOST NEW_OUTPUT_DIRECTORY` from the H26 evidence directory with working SSH authentication and the known reef host key. Run `python -B verify_run.py NEW_OUTPUT_DIRECTORY` afterward for the independent 66-case/184-assertion, hash, binding, count and SQLite-integrity checks; omit the path to validate the archived `run` directory. [Design guide](../00_Design_Guide.md) · [Decision register](../02_Decision_Register.md) · [Integrated design](../03_Integrated_Design.md) · [Shared baseline](../01_Shared_Baseline.md)

**Actual local archive file**  
`E:\Reef\REEF_Design_Documents\Topic_Conclusions\D10_Validation_Feasibility_and_Initial_Scope_H26.md`
