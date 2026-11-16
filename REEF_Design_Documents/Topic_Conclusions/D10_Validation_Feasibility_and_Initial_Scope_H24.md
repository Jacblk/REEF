# REEF D10/H24 | Killing the Windows witness at rollback-journal deletion

**Report dated 15 November 2026 · Live SSH run on reef · 67 of 67 guest cases and 189 of 189 guest assertions passed**

The main database file contained the signed C1 decision at **both** kill points. When the rollback journal survived the kill, the restarted witness recovered the original undecided reservation. Reef sealed an abort, released the reservation and allowed one I1→I2 replacement. When the native journal deletion had succeeded, the witness reopened with the original committed decision. Reef verified the signed receipt, wrote exactly one C1 and blocked replacement. Both original callers had received “External checkpoint unavailable.” [Guest replies and counts](D10_H24_Evidence/run/results.json) · [Windows run record](D10_H24_Evidence/run/run-control.json)

## Test conditions and physical evidence

Run `ec514f0dae40f8e5` used SSH as `reef-admin` on `reef-core-01` from 22:43:39 to 22:44:23 on 14 November (America/New_York). Each branch used a fresh synthetic I1/v1, the standing acceptance rule and its own generation-0 reservation for `accept-I1`. On Windows, SQLite 3.50.4 used the NTFS host volume with `journal_mode=delete` and `synchronous=FULL`. In this single-database mode SQLite writes the changed database pages before deleting the rollback journal. [SQLite’s single-file commit sequence, §§3.9–3.11](https://www.sqlite.org/atomiccommit.html) · [H20 decision protocol](D10_H20_Evidence/decision_witness.py)

The test armed a virtual filesystem (VFS) hook from the original H20 request handler. It stopped the real SQLite `xDelete` call on the original thread for the exact witness database journal. The hook copied the files as bytes and counted HTTP headers and body bytes. The controller verified the copies, terminated the Windows process, and matched the raw file hashes again after death. The successor witness made the first SQLite open of the **actual** database. All forensic opens used disposable copies. [Windows hook](D10_H24_Evidence/witness_boundary.py) · [Native VFS interception](D10_H24_Evidence/journal_vfs.py) · [Page verifier](D10_H24_Evidence/page_evidence.py)

| Observation | Database pages written, journal still present | Journal deleted, reply still unsent |
| --- | --- | --- |
| Native boundary | The hook stopped before forwarding the journal deletion. The 53,248-byte main file and 16,928-byte journal were both present. | The native Win32 deletion had returned `SQLITE_OK` (0). The 73,728-byte main file was present and the journal path was absent. |
| Main file decoded by itself | Signed C1, a `committed` row, and the paired request and decision audit at provisional sequence 8. | Signed C1, a `committed` row, and the matching audit pair at event 41. |
| Journal and playback | Four checksummed 4,096-byte page records differed from the updated main file. They covered page 10 (decisions), 7 (request audit), 13 (decision audit) and 1 (database header). Applying the journal to a clone restored the undecided reservation, no receipt and no successful original commit audit. Independently reconstructing the pages produced the same complete database bytes. | The clone reopened as committed, retained the signed receipt and event 41, and kept exactly the captured main-file bytes. |
| Actual restart | Windows PID 7944 was killed. PID 21360 reopened the same database with the original claim pending and undecided. The journal had been removed by the time recovery queried the witness. | Windows PID 21360 was killed. PID 26232 reopened the same database with the original claim pending and committed. Its receipt and audit matched the capture. |
| Original reef caller | The witness sent **zero HTTP response bytes**. Reef PID 41713 saw `RemoteDisconnected` after 0.481 s, returned “External checkpoint unavailable.” and exited normally. | The witness also sent **zero HTTP response bytes**. Reef PID 42416 saw `RemoteDisconnected` after 0.482 s, returned the same reply and exited normally. |

The three witness processes used the same installation and port 59270. Both forced terminations returned exit code 1, and both guest RPCs ended within their four-second timeout. Across each restart the claim fingerprint, operation, base generation, base and target state and visibility digests, and expected receipt hash matched the original reservation. Reef retained an authenticated prepared marker, open I1 and zero local commitments or receipts until authorized recovery. [Before-deletion cut](D10_H24_Evidence/run/before-witness-kill-undecided.json) · [After-deletion cut](D10_H24_Evidence/run/before-witness-kill-decided.json)

The pre-deletion capture retained the journal until the writer died and released its locks. The unlocked clone’s SQLite playback and independent reconstruction both produced SHA-256 `c76e4874320c9fbbf39a6bc2ebc0e51e90fd2821b5b54d1ec1c19e3eb46d208e`. The first durable event numbered 8 was a later `read` by the successor. The interrupted writer’s successful `decide_commit` entry did not survive. [Pre-deletion page analysis](D10_H24_Evidence/run/page-analysis-undecided.json) · [Captured main file and journal](D10_H24_Evidence/run/page-images-undecided.zip) · [Post-deletion page analysis](D10_H24_Evidence/run/page-analysis-decided.json) · [Captured post-deletion file](D10_H24_Evidence/run/page-images-decided.zip)

## Pass criteria and actual replies

| Pass criterion | Journal survived | Journal had been deleted |
| --- | --- | --- |
| Hold requests during the outage | Diagnostics reported “external checkpoint unavailable”. Decision, delivery, outsider status, recovery, replacement, repeat acceptance and fresh I3 each returned “External checkpoint unavailable.” Guest state stayed at the base. | Same replies and state. |
| Fence writes while the reopened reservation is pending | Diagnostics reported “write pending”. Decision status, replacement, repeat acceptance and fresh I3 returned “Outcome unknown.” Delivery returned “Queued.” for `queue-I1`. Outsider status and recovery returned “No result is available to this caller.” Guest receipt lookup found no receipt. | Same replies and state. |
| Refuse unsupported release | Windows rejected the older H18 base-state finish with HTTP 409 (event 18). | Windows rejected the premature finish and the competing abort with the original claim (events 52 and 53, both HTTP 409). |
| Resolve the original acceptance | Recovery read the explicit `undecided` record. Windows sealed it as aborted (event 22), then released the claim at generation 0 (event 23). Reef returned “Original acceptance did not commit.” for `accept-I1`. | Recovery verified the signed receipt and installed accepted I1, C1, its receipt and committed marker. The state and visibility matched the original target. Windows finished at generation 1 (event 57). Reef returned “Original acceptance committed.” for `accept-I1` and C1. |
| Preserve the decision on retry and resume permitted writes | A delayed commit using the original claim and a byte-matching receipt received HTTP 409 (event 25). Repeat recovery and acceptance returned the original noncommit result. Status returned “Open as of this check.” Replacement and retry returned “Replaced.” for the same I2/v2. Final generation 1. | Repeat recovery and acceptance returned C1. Status returned “Accepted on v1.” I1→I2 returned “Replacement did not take effect.” I3 admission and retry returned “Queued.” for the same `queue-I3`. Final generation 2. |

In the first branch the captured main file contained receipt SHA-256 `88035e3d9ba4bdf1111a4e9c5d6fc03e03da6ebe9f2696bca18ba9cb2490b27b`. After rollback the aborted record retained the expected hash and no signed receipt. The delayed-commit probe reconstructed its signed bytes in an isolated in-memory copy. In the control the interrupted request, the main-file capture, the reopened witness and the receipt verified on reef all matched SHA-256 `2aee7f0d5288649cd99c876636f798ce1327b429064d45662d8a6581d9a865e0`. The receipt bound S, I1/v1, the standing rule, tick 8, order 1, `accept-I1` and C1. All 72 request rows, 38 decision-audit rows and three witness starts matched the saved SQLite database. [Ordered Windows audit](D10_H24_Evidence/run/host-record.json) · [Final witness database](D10_H24_Evidence/run/external-checkpoint.sqlite)

## Commitment counts and side effects

| Stage | Journal survived · commitments / receipts | Journal deleted · commitments / receipts | Admission charges / permission rows |
| --- | ---: | ---: | --- |
| After the missing reply and while offline | 0 / 0 | 0 / 0 | 2 / 20 in each |
| After recovery and repeat recovery | 0 / 0 | 1 / 1 | 2 / 20 in each |
| After the permitted write and retry | 0 / 0 | 1 / 1 | 3 / 30 after I2, 3 / 28 after I3 |

Only the separate I2 or I3 admission incurred a charge. The first branch ended with one I1→I2 link. The control had zero replacement links. Notifications, wakes, work, payments, data grants and retry effects stayed at zero. B remained asleep. [Before and after states for each operation](D10_H24_Evidence/run/results.json)

## Scope and filing

H24 establishes the file contents visible to Windows and the outcome of witness-process termination with the OS, volume and SSH tunnel running. Power-loss durability is outside the tested scope. H23 captured an open SQL transaction before the pager completed writeback. H24 captured the main file and journal during the native deletion call. To replay on the tested Windows CPython and SQLite build, keep the H12–H24 evidence directories together and run `python -B run_live.py USER@HOST NEW_OUTPUT_DIRECTORY` from the H24 evidence directory with working SSH authentication and the known reef host key. [H23 comparison](D10_Validation_Feasibility_and_Initial_Scope_H23.md) · [H24 SSH controller](D10_H24_Evidence/run_live.py) · [Guest cases](D10_H24_Evidence/run_probe.py)

The design guide H60, decision register H60 and integrated design H58 §64 index H24 under shared baseline H18. [Design guide](../00_Design_Guide.md) · [Decision register](../02_Decision_Register.md) · [Integrated design](../03_Integrated_Design.md) · [Shared baseline](../01_Shared_Baseline.md)

**Actual local archive file**  
`E:\Reef\REEF_Design_Documents\Topic_Conclusions\D10_Validation_Feasibility_and_Initial_Scope_H24.md`
