# G1 private-state fixture bindings

> Publication note: Machine-local evidence links lead to availability notices for artifacts not included in this snapshot. Original Markdown bytes are preserved; see [publication notes](../../../PUBLICATION_NOTES.md).

**All 14 specified branches passed in three local runs on 15 November 2026.** X01, X05 and X06 used separate invocations and scratch parents. Each branch started with a fresh domain, credentials and SQLite database. The three runs recorded 284 passing assertions. [G1 acceptance specification](../D10_G1_Private_State_Acceptance_Spec.md) · [Recorded results and scope](../D10_G1_Private_State_Acceptance_Report.md)

## Pre-run bindings

| Item | Binding or value to record |
| --- | --- |
| Runtime | Windows NT 10.0.26200 on `PC-20260808MZPC`. Interpreter `C:\Users\Administrator\AppData\Local\Programs\Python\Python314\python.exe`, CPython 3.14.7, stdlib SQLite 3.50.4. |
| Operator | `PC-20260808MZPC\Administrator`, SID `S-1-5-21-2615386181-3286069009-2783427957-500`. WindowsIdentity and `whoami /user` agreed. The existing token has local administrator privileges. The driver, workers and verifier use that account. Their fixture tokens govern service-level permissions. |
| Private scratch and ACL | A separate NTFS scratch parent under `%LOCALAPPDATA%` was verified before each run. The operator SID owned each parent. Its protected DACL granted inheritable Full Control to the operator SID and Local System (`S-1-5-18`). Files created directly in each parent inherited these entries. The generated run directories had their own ACLs, described below. [X01 preflight (not included)](../../Evidence_Access.md#external-013) · [X05 preflight (not included)](../../Evidence_Access.md#external-028) · [X06 preflight (not included)](../../Evidence_Access.md#external-045) |
| Actors | Four per-branch tokens identify `A` (separate write and result-query grants), `denied` (denial control), `core` (ordinary Core without private result access), and `control` (changes grants, expires the window or marks a known restore). The trusted verifier uses a separate read-only database connection with `PRAGMA query_only=ON`. Only the operator receives its private fixture observations. |
| Object and service | One synthetic private object starts at `h0`. Each version holds a 4,096-byte body and its required 256-byte attachment. Reception and sealing stage a candidate. Publication through `fixture.perform` commits the new head, adopted version, receipt, attachment reference and charge in one private transaction. Each worker opens its own SQLite connection in DELETE journal mode with `synchronous=FULL`. Writer probes record effective settings and transaction state at publication barriers. |
| Storage and evidence | Each branch uses its own directory and `state.sqlite`. X06.restore makes a SQLite backup named `sealed-h0.sqlite`, imports it as `restored.sqlite` and sets a write hold before serving the target. The verifier's later source observations stay in driver memory during the branch and are exported separately from service inputs. No external witness participates. |
| Bounds and cleanup | Budget 64 MiB per branch, including its evidence file at export. The driver samples file sizes between actions and during backup. It sets no OS disk quota. The driver waits up to 5 seconds for a worker reply or barrier, with 120 seconds per branch plus bounded worker cleanup. Use one publisher, one private verifier and at most one explicit retry per mutating-call check. The eligibility window lasts 300 monotonic seconds on the same OS boot. X05.expired explicitly closes the window and expires the original receipt. The operator owns manual cleanup. The driver records the review and cleanup deadline as 24 hours from run start. |

## Selecting a case

The command below records the X01 invocation from the fixture directory. For a future run, select its own verified private scratch parent outside the design archive.

```powershell
& 'C:\Users\Administrator\AppData\Local\Programs\Python\Python314\python.exe' -B driver.py --case X01 --scratch-root 'C:\Users\Administrator\AppData\Local\REEF-G1-X01-20261115-3a0dec1a'
```

Use `X01`, `X05`, `X06`, `all` or one branch name as the value of `--case`. Each branch name selects a single entry in the corresponding module's `CASES` table.

- **X01** exercises reception, append, seal and publish. `X01.valid` covers lost reception/seal acknowledgements and a repeated publication. `X01.immutable` attempts a sealed edit. `X01.limit` attempts byte 4,353. `X01.adoption` omits adoption. `X01.denied` revokes the write grant. [X01 and X05 entries](cases.py)
- **X05** exercises publish, lookup and grant/window controls. `X05.lost` suppresses the committed reply. `X05.history` queries the original receipt after a later publication. `X05.conflict` changes the expected head under the original ID. `X05.private` checks write-only acknowledgements and denial projections. `X05.expired` delivers a delayed request after closure. [X05 entries](cases.py)
- **X06** exercises worker termination, ordinary reopen and known restore. `X06.before` terminates at E4 before publication writes, `X06.pending` at E5 with uncommitted rows, and `X06.committed` at E6 after commit and before the reply. `X06.restore` checks historical uncertainty and write refusal across a subsequent ordinary restart. [X06 entries](fault_cases.py)

## Reading the output

The runs started on 15 November 2026. The recorded manual cleanup deadlines fall on 16 November 2026. All times below are New York local time and the cleanup owner is `Administrator`.

| Group | Start | Passed branches / assertions | Cleanup deadline | Records |
| --- | --- | --- | --- | --- |
| X01 | 06:00:33 | 5 / 66 | 06:00:33 | [Binding (not included)](../../Evidence_Access.md#external-006) · [Results (not included)](../../Evidence_Access.md#external-012) · [Verification (not included)](../../Evidence_Access.md#external-015) · [Evidence ZIP (not included)](../../Evidence_Access.md#external-014) |
| X05 | 06:09:41 | 5 / 139 | 06:09:41 | [Binding (not included)](../../Evidence_Access.md#external-021) · [Results (not included)](../../Evidence_Access.md#external-027) · [Verification (not included)](../../Evidence_Access.md#external-031) · [Evidence ZIP (not included)](../../Evidence_Access.md#external-030) |
| X06 | 06:16:59 | 4 / 79 | 06:16:59 | [Binding (not included)](../../Evidence_Access.md#external-039) · [Results (not included)](../../Evidence_Access.md#external-044) · [Verification (not included)](../../Evidence_Access.md#external-048) · [Evidence ZIP (not included)](../../Evidence_Access.md#external-047) |

In `X01.valid`, attempts 8–9 showed a sealed candidate at `h0` with zero publication receipts and charges. Attempt 10 committed `O1` at `h1`. Attempt 11 returned the same receipt. The two committed views each contained one new version, one publication receipt and one charge for 4,352 logical bytes. The four X01 refusal controls preserved `h0` with zero publication charges. All five final X01 databases matched the verifier records and passed integrity and foreign-key checks.

The generated run, branch and evidence directories had protected DACLs granting Full Control to OWNER RIGHTS, SYSTEM and BUILTIN\Administrators. Their owner was BUILTIN\Administrators. SQLite and JSON files inside those directories inherited these entries. Preserved ZIPs reside directly under their respective scratch parents. [X05 ACL inventory (not included)](../../Evidence_Access.md#external-029) · [X06 ACL inventory (not included)](../../Evidence_Access.md#external-046)

The driver prints the new run directory. `binding.json` records the runtime, source hashes, case selection and cleanup owner/deadline. `results.json` lists verdicts and output sizes. `evidence/<branch>.json` records ordered requests, writer probes, independent committed reads, reply delivery or loss, and assertions. Private verifier records stay outside the caller's response. If an evidence export would exceed the branch budget, the index records the gap and the file is omitted. A failed assertion is **fail**. An unavailable or unreached observation is **insufficient evidence**. A harness blocker is **blocked**. After the first nonpassing branch the remaining selected branches are **not run**. A **pass** applies only to that branch's observed local behavior. [Driver](driver.py) · [Service](fixture.py) · [Verifier](verifier.py)

The fault cases terminate a test worker or import a known fixture snapshot. VM and host power loss, silent rollback, physical durability, remote side effects and recovery from independently held materials are outside the scope of these cases.
