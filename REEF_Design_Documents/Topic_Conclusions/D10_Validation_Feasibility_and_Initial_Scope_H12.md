# REEF D10/H12 | Accepted invitation with a lost receipt

**Report dated 15 November 2026 · SSH runtime evidence from reef-core-01 · Synthetic invitation I1/v1**

A received a queue receipt and then timed out with **zero bytes of acceptance reply**. A subsequent lookup returned **“Accepted on v1.”**, operation `accept-I1`, decision order 1, commitment `C1`. Killing the writer just before the same commit produced the other outcome, **“Open as of this check.”** The pre-commit store contained zero acceptance receipts and zero commitments. Both cases retained one queue entry and one admission charge for I1. [H11 specification](D10_Validation_Feasibility_and_Initial_Scope_H11.md) · [Final run, including the before/after records](D10_H12_Evidence/results.json)

## 1. What ran

The SSH session authenticated as `reef-admin` on `reef-core-01`. Inspection of the lab directory, service list, listening TCP ports, `/opt` and `/srv` found no deployed invitation endpoint. H12 therefore exercised a purpose-built Python service and isolated SQLite databases on the VM’s ext4 filesystem. The service implemented the two records and query contract proposed in D09/H4. The writer used WAL journaling and full synchronous commits. Each verification lookup opened its own read-only connection. [D09/H4](D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H4.md) · [Fixture](D10_H12_Evidence/fixture.py) · [Query entry point](D10_H12_Evidence/access.py)

| Run condition | Value |
| --- | --- |
| Execution environment | Ubuntu 26.04.1 LTS, kernel 7.0.0-43-generic, Python 3.14.4, SQLite 3.46.1, UID 1000. Final run 19:57:51–19:57:52 on 14 November, America/New_York. |
| Caller and invitation setup | A sent I1/v1 to sleeping B. A separate invitation I9 belonged to other parties. An entrusted service acting under B’s standing rule accepted at fixture tick 8. The scoped terms expired at tick 20. Principal queries ran at tick 10. |
| Clocks and evidence | The test controlled the invitation clock. The socket timeout and application reply-byte counts were measured on reef. Signed fixture receipts bound issuer S, I1/v1, operation, actor, order, effective action, tick and commitment. The verifier used a test-only symmetric key. |
| Observation boundary | Caller output and the privileged observer trace used separate channels. Independent SQLite reads counted rows and compared a digest over every application table. Effects such as wake, work, payment and data grants were entries in the fixture’s effect journal. |

## 2. Commit boundary and caller replies

| Experiment | What happened on reef | Fresh lookup and pass criterion |
| --- | --- | --- |
| Committed acceptance, reply dropped | S’s writer produced a 284-byte serialized reply. The loopback relay held it 46.0 ms after A started waiting, forwarded 0 bytes and kept the connection open. A timed out after 601.3 ms with “Queued. Acceptance unknown.” | A read “Accepted on v1.” from S. The retained decision and receipt both referred to C1. **Pass.** |
| Interrupted immediately before commit | After staging the commitment, decision and receipt, the writer reached a SQLite trace barrier immediately before `COMMIT`. An independent connection still saw the original state. The parent killed the blocked writer with `SIGKILL` (exit −9), waited for termination and reopened the store. A received zero reply bytes. | A read “Open as of this check.” The pre-commit and recovered stores had the same digest, with no acceptance receipt or C1. **Pass.** |
| Fault placement and transport controls | In separate fresh stores the writer exited after commit (72) or before commit (71). Both reply pipes ended with 0 bytes. A forwarding control on the same loopback path delivered all 284 bytes. | Fresh readers recovered C1 only after the post-commit cut. The forwarding control gave A the original acceptance directly. **Pass.** |
| Repeat, concurrency and late receipt | A repeated in a fresh session while B queried concurrently on a separate connection. At fixture tick 22 A verified a delayed copy of the original receipt. | Both parties got `accept-I1`, order 1 and C1 after commit. In the pre-commit run both saw “Open as of this check.” The delayed copy still identified C1. State digests matched across each read or concurrent batch. **Pass.** |

**Side-effect counts for I1 after the interruption and after all principal lookups**

| Fault point | Queue entries / charges | Effective decisions / receipts / commitments | New notifications / wakes / work starts / payments / data grants / retries caused by lookup |
| --- | --- | --- | --- |
| After commit | 1 / 1 at both reads | 1 / 1 / 1 at both reads | 0 / 0 / 0 / 0 / 0 / 0 |
| Before commit | 1 / 1 at both reads | 0 / 0 / 0 at both reads | 0 / 0 / 0 / 0 / 0 / 0 |

B’s synthetic Habitat stayed asleep. The custody deadline stayed at tick 40. The unchanged whole-store digests also cover unrelated invitations and grants. The observer recorded receipt bytes and signatures separately from the fields shown to callers. [Transport and kill witnesses](D10_H12_Evidence/transport.py) · [Principal cases](D10_H12_Evidence/principal.py)

## 3. H11 §4 access checks

| Caller and condition | Actual outward reply and observed effect | Verdict on the fixture |
| --- | --- | --- |
| A and B with current case rights | Delivery returned “Queued.” with `queue-I1` and source “B inbox”. Decision returned “Accepted on v1.” with S, `accept-I1`, order 1 and C1. The pre-commit decision reply contained only “Open as of this check.”, I1/v1 and S. | Pass |
| A after B closed contact | Checking the original still returned C1. A fresh delivery returned “No result is available to this caller.” Both calls left the store unchanged. | Pass |
| Status-only delegate or reviewer | The status response contained only `{"status":"Accepted on v1."}`, or “Open as of this check.” in the pre-commit control. Payload, receipt export, unrelated IDs and a write on an open offer were denied. B’s separately authorized write on an equivalent open offer produced one C1. | Pass |
| Revoked or expired delegate | The previously valid session returned “No result is available to this caller.” for both the real and invented IDs. Presenting the old receipt did not restore access. A write-only replayer also received the denial. | Pass |
| Unrelated party, Core operator, creator, funder and relay | Each received the same one-field denial for I1 and invented I8, including requests for logs. A and B were also denied access to the unrelated invitation. B’s permitted payload read and receipt export succeeded as positive controls. | Pass for the offered interface |

## 4. H11 §5 evidence and competing operations

Each row below used a fresh synthetic history. Quoted statuses are from the recorded replies. The result file retains the full payloads and the associated state comparisons. [Evidence variants](D10_H12_Evidence/variants.py) · [Raw results](D10_H12_Evidence/results.json)

| Evidence or condition | Actual reply and check | Verdict |
| --- | --- | --- |
| S’s copy expired, B’s copy survived | At 45 B’s authorized verifier returned “Accepted on v1.” and C1 from its retained copy. S denied A at 45. B’s grant also denied verification at 51. | Pass |
| Only queue evidence and an admission charge | Delivery returned “Queued.” Decision returned “Outcome unknown.” with “Original source unavailable.” The queue proof and the charge survived. | Pass |
| Commit interrupted | After the writer settled, both parties read “Open as of this check.” on independent connections. The observer found zero effective decisions, receipts and commitments. | Pass |
| Acceptance and revocation in both orders | Reversing response delivery did not change the winning operation. The loser received “Already decided.” A’s lookup returned “Accepted on v1.” with C1 or “Revoked on v1.” with no commitment, according to the first effective write. | Pass for the two controlled orders |
| Conflicting receipts | Two copies of S signed opposite effective outcomes at order 1 for the same terms. The verifier returned “Disputed. The effective order cannot be verified.” Wrong-issuer and wrong-binding controls returned “Outcome unknown.” | Pass |
| Covered, closed window | A received “No valid acceptance was recorded for I1/v1 at S during [0, 20).” Submissions released through the tested writers after tick 20 could not change the history. | Pass |
| Missing final writes, outstanding writer, lost verifier, stale restore | Each returned “Outcome unknown.” The replies identified, respectively, incomplete coverage, an unresolved writer, unavailable verification material, and incomplete coverage of the restored source. The stale image said “open” although the live store contained C1. | Pass with the recovery correction below |
| Full pool, retry and pending delivery | New admission returned “This attempt was not queued.” An identical retry returned “Queued.” and the original operation. Changed terms returned “Conflicting terms.” The store digest was unchanged across these three calls. With a second submission still pending, A’s lookup reported the first refusal and overall “Delivery unknown.” After that worker settled it returned overall “Queued.” and `queue-I3`. | Pass |
| Replacement | A prior acceptance returned “Replacement did not take effect.” A forced rollback left only I1 open. A successful replacement and its retry returned “Replaced.” with one link, one I2 entry and one I2 charge. After the link was removed both offer queries returned “Outcome unknown.” A’s separate commitment queries returned “Commitment unverified.” for both IDs. A status-only delegate was denied. | Pass |
| Evidence custody during a dispute | Without authority, funding or capacity, the slot rejected the extension and released its 234 payload bytes at tick 40. With all three, it held the governed copy to tick 48, released it and admitted another equal-size copy. The parties’ retained receipts still yielded “Disputed.” | Pass for the file-backed slot |

### A failing recovery control and its rerun

An additional test restored I1 from before B accepted, supplied the “coverage incomplete” condition, and sent two otherwise valid writes at tick 10. Acceptance correctly returned “Outcome unknown.” In the first fixture, replacement returned **“Replaced.”**, closed I1, opened I2 and added a queue charge while the live store already held C1. That run **failed** the requirement to hold affected writes during reconciliation. [Original failure on reef](D10_H12_Evidence/initial-recovery-hold.json)

The corrected replacement path checks current authority and evidence coverage inside the transaction. On the same restored history, both writes returned **“Outcome unknown.”** I1’s stored state, links, commitments, queue and charges all matched the before snapshot. Fresh admission on a restored store with spare capacity was also held. [Corrected rerun on reef](D10_H12_Evidence/final-recovery-hold.json)

## 5. H11 §6 verdicts and coverage

| Pass criterion | H12 judgment |
| --- | --- |
| Correct recovery | **Pass.** A recovered precisely the original effective operation and commitment after losing its reply. The pre-commit control produced no phantom receipt or commitment. |
| Read-only behavior | **Pass on the exercised query paths.** Fresh, repeated, concurrent and denied lookups preserved the measured state. Intentional writes and custody expiry have their own before/after comparisons. |
| Evidence and access | **Pass on the synthetic interfaces.** Status-only, denial, open, accepted, revoked, disputed, unknown and scoped-negative replies matched the available evidence and current grants. The first replacement implementation failed the cross-writer recovery check. The corrected version passed its rerun. |
| Run record | **104/104 final case records passed** on reef, plus the separately recorded rerun of the initial recovery failure. The 104 records comprise 3 transport and kill witnesses, 10 principal and admission checks, 64 access checks, 23 evidence variants and 4 pending-delivery queries. The final transcript identifies the host, runtime, UTC times, source hashes, case IDs, outputs, snapshots and verdicts. |

The case counts describe these fixtures. Identity and clock inputs came from the harness. A trusted observer supplied coverage and writer-settlement flags. Reply equality covers visible fields, errors and supported request kinds. Human and recovery UIs, operating-system log ACLs, timing side channels, real Habitat or billing adapters, and independent-host recovery were outside the executable surface. The run establishes local process-interruption behavior on one VM. Production invitation validation and the wider REEF gates remain open.

## 6. Filing and replay

No new architecture decision or rejection was recorded. Register totals are B32/P58/Q34/R5 and the shared baseline is H18. The guide and register advance to H48 and the integrated design to H46 §52. Their preceding versions were archived. [Guide](../00_Design_Guide.md) · [Register](../02_Decision_Register.md) · [Integrated design](../03_Integrated_Design.md)

The evidence directory contains the exact final Python sources and downloaded JSON. To repeat on Linux, place the directory on a writable filesystem with Python 3.14 and `findmnt`. From that directory run `python3 -B run_probe.py new-results.json`. The runner creates fresh stores, uses loopback and child processes, and removes its temporary stores after recording observations. The separate recovery witness runs with `python3 -B recovery_hold.py`. [Runner](D10_H12_Evidence/run_probe.py) · [Recovery witness](D10_H12_Evidence/recovery_hold.py)

**Actual local archive file**  
`E:\Reef\REEF_Design_Documents\Topic_Conclusions\D10_Validation_Feasibility_and_Initial_Scope_H12.md`
