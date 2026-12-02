# Private-rule revision: preparation and authorized execution

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/g4_cognition/REVISION_RESULTS.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../../docs/development.md) for the active layout.

**Final live result: pass.** The authorized enrolled-B run completed three normal
KVM visits, one private rule revision and an identity-only return. Independent
verification passed. See [Authorized execution](#authorized-execution) for the
raw evidence, earlier failed admission attempts, limits and cleanup observations.

The following sections retain the Phase 1 preparation record. During that phase,
no Reef authentication, deployment, Habitat start, enrolled B write,
model-provider request, Git commit or push occurred. The repository and remote
`main` both resolved to `b5944db510ea745e8e22a8d90393702458037061`; the initial
working tree and index were clean and there were no unpushed commits.

## Verified facts and implementation

The [acceptance specification](REVISION_SPEC.md) was written before implementation.
The [binding table](REVISION_BINDINGS.md) separates locally verified historical
anchors from unknown current Reef conditions. The successful H40 archive was
rehashed and independently verified; it establishes the isolated-copy sequence
`4 -> 5 -> 6 -> 6`, not a repaired run or revision on enrolled B. Earlier partial
results and the failed repair attempt remain unchanged.

The existing identity entry now supports one distinct generation-6-to-7 private
rule revision. It binds a fresh operation, expected head, parent rule, bounded
new rule and B's reason. It preserves original adoption, deferral and activity
records. Original-operation lookup and exact retry return the original receipt;
changed payloads and stale writers cannot publish. Historical reads never select
an old rule as current. Missing chain evidence latches a private safety pause
that survives a new process and restoration of the missing bytes.

The [guest protocol](revision_protocol.py) and [guest shell](rule_revision_guest.sh)
exercise keep, revise and postpone as valid branches under an explicitly authored
policy. Only revision saves a new rule. Its first successful receipt is withheld;
lookup and retry recover that original operation without another publication.
B may request one follow-up or decline it. Return reads the effective rule and
original receipt, checks the old deferral separately, and reevaluates only the
original invitation. Missing or changed invitation evidence remains unknown.

The [enrolled coordinator](rule_revision_stage.py) reuses the existing launch,
single-use opportunity, private worker, release, account and outlet primitives.
It admits A and B under distinct operator grants and C only under B's recorded
opportunity. It never copies or resets B, installs code, creates an invitation or
restores the Inbox. Its local transport supports the larger bounded receipt
frames without changing the historical Habitat implementation. Failures retain
their observations and final raw state when readable, and stop only the original
scoped unit invocation. Its summary means observations are complete, not that an
independent verifier accepted them.

The [independent verifier](verify_revision_run.py) reconstructs publications,
receipts, guest choices and lost-reply ordering from raw evidence. The separate
[history verifier](revision_history_evidence.py) requires the complete retained
chain down to the original SQLite completion and compares guest history responses
to those bytes. Live acceptance additionally requires original authorization,
source and installed-entry observations, actual roles, KVM, image identity,
single-use grants, optional-window completion, calibrated network observations,
normal process exits and scoped runtime cleanup. Storage-only evidence remains
partial. An unavailable invitation is reported separately as unknown.

## Verification scope

Final result: **129 passed, 13 explicitly skipped, zero failures across 13
supported modules (142 discovered tests)**. One additional Linux-dependent
module was unavailable on Windows, as detailed below. Python syntax checks,
`git diff --check`, and the repository publication/preservation verifier passed.
The publication verifier checked 598 original files, 287 original Markdown
snapshots, 311 original non-Markdown files and the existing H27 evidence.

The final offline test inventory, raw outputs, frozen source manifest and archive
digests are retained in the restricted preparation package described below.
All controls use new disposable fixtures. No historical evidence was corrupted
or used as writable test state.

| Required behavior | Offline evidence | Live status |
| --- | --- | --- |
| One valid revision and one generation advance | File-backed store and real-shell integration | Not exercised on enrolled B |
| Lost reply, original query, identical retry | File-backed receipt checks and guest-frame ordering | Not exercised |
| Conflicting retry and stale writer | Requests rejected with original state preserved | Not exercised |
| Keep and postpone | Both guest branches pass with zero publications | Not exercised |
| Historical receipts and normal identity return | Fresh-process and shell controls recover original and effective rules | Not exercised |
| Historical read without reactivation | Old version remains readable; current generation stays 7 | Not exercised |
| Insufficient evidence | Persistent unknown/write pause survives fresh process and evidence restoration | Not exercised on enrolled B |
| Privacy | Logical unauthorized-role denial passes; real Linux checks are separately skipped | Unknown |
| Admission and scoped release | Offline grant, ordering, transport and stop-authority controls | Actual accounts, KVM and cleanup unknown |
| Independent evidence checks | Two- and three-visit synthetic raw-evidence controls plus tamper/missing-evidence rejection | No new live archive exists |
| Existing behavior | Relevant storage, archive, source/admission and scoped-cleanup regressions | Linux-only controls remain unexecuted |

Windows tests replace POSIX ownership, locking and directory-sync boundaries in
the portable file-store fixture. They establish logical behavior, not Linux ACLs,
real accounts, power-loss durability or KVM. The real guest shell ran through the
existing Git Bash with command adapters; the stock BusyBox under actual B remains
a required Reef gate. The old `test_return_admission.py` module could not import
on Windows because `grp` is unavailable; it is not counted as passed. The new
coordinator's portable grant checks and the existing wrapper/admission controls
are separate evidence.

From the repository root, each supported test module can be reproduced with
`python -B -m unittest discover -s prototypes/g4_cognition -p "$TEST_MODULE" -v`,
where `TEST_MODULE` is one of the exact module names in the retained
`checks/summary.json`. Run `python -B tools/verify_publication.py` separately.
No stage or live driver is invoked by these commands.

## Restricted preparation artifacts

The retained directory label is
`REEF-G4-Revision-Preparation-20261123T115334Z-49b509c2`, inside the established
restricted operator evidence location. Exact machine-local locations remain in
the private audit and the delivery message. Source timestamps are preserved as
recorded; the final test interval is
`2026-11-23T12:19:30.204183+00:00` through
`2026-11-23T12:19:41.431599+00:00` (original UTC observations).

- `local-binding-audit.json`: historical archive and local identity audit.
- `historical-isolated-verification.json`: independent H40 isolated-run readback.
- `checks/`: exact per-module stdout/stderr and final summary; includes the
  unavailable Linux module's original import error and publication results.
- `revision-source.tar.gz` and `revision-source-manifest.json`: current reviewed
  source bytes and every member's size/SHA-256. The prior 198-member dependency
  layout is reused, with the new revision files and acceptance documents.
- `source-binding.json`: frozen source archive digest, init digest, installed
  entry-module digests, and accepted terms digest. It issues no authorization.
- `revision-preparation-evidence.zip`: the separately sealed Phase 1 package.
  Its independently recomputed archive SHA-256 is delivered with the package;
  every manifest-listed member is checked after sealing.

## Preparation review and proposed next phase

Standards and specification reviews were performed separately. Findings about
receipt-reason binding, manifest compatibility, failure-state capture, historical
evidence completeness, actual-source observations, runtime cleanup and the older
1024-byte transport limit were corrected and checked. The historical H32 revision
fixture and all archived evidence remain unchanged. No baseline, integrated
design, decision register, H version or B/P/Q/R entry was changed.

The proposed live scope is the [binding table](REVISION_BINDINGS.md): deploy the
reviewed frozen public source and the two changed entry modules, restore only the
original authorized Inbox query endpoint if required and corroborated, and admit
at most three enrolled B starts. A and C publish no rule; B may publish one
generation-7 edition or publish nothing. The only additional private-state write
on uncertainty is `B/private/return-paused.json`, relative to the private registry.
At most one B-requested follow-up ledger record is permitted. The original
invitation, rule versions, receipts and completed activities are preserved.

At the end of preparation, current SSH identity/boot, live B head and ACLs, installed hashes, resource
headroom, original Inbox currentness, derived image hash and fresh opportunity
windows still required admission observations. No unknown prerequisite could be
treated as passed. The runner refuses a missing binding; no current grant is
issued by that preparation. Explicit live authorization was still necessary.

The preparation proposed the commit message
`Add bounded private rule revision preparation`. The target is the configured
upstream `origin/main`, with no pre-existing unpushed commits. Approval covered
only this task's 16 disclosed files. The later user instruction authorized live
execution first and publication after verification.

## Authorized execution

The user explicitly instructed: "Execute live first, then push." The original
statement is retained in the restricted operator authorization record. This
covered the previously disclosed source deployment, two installed entry modules,
original Inbox endpoint restoration, at most three enrolled B starts and the
bounded private writes. No additional Habitat was started by the two preceding
failed admission attempts.

The final run is `9fa718bdfc96402d9ec259b92eb30ae5`, on the pinned Reef identity and
boot `d4c09c50-0990-4a92-893a-f774f3d91a23`. Its recorded stage interval is
`2026-11-23T07:54:37.829724-05:00` through
`2026-11-23T07:56:39.588355-05:00` (America/New_York; original timestamps).
The operator verified that B and the entry referred to the enrolled filesystem,
not isolated bind-mounted copies. Initial B generation, edition and head-file
digests matched the preparation anchors.

The explicit authored-policy inputs were `consider_revision=true`,
`candidate_available=true`, and `request_followup=true`. They selected revision
and one optional follow-up. This is an authored fixture policy, not evidence of
general autonomous cognition. Keep and postpone remained valid tested branches;
neither was selected in this live run.

### Preserved failures and corrections

Before any Reef execution, a real JSON roundtrip exposed an integer-versus-string
edition-key mismatch in receipt validation. The protocol now normalizes only
its validation view, and the file-backed guest control crosses the actual JSON
boundary. Its failing `KeyError: 6` and passing rerun are recorded separately.

| Attempt | Observed result | Enrolled effects |
| --- | --- | --- |
| `e67dd206f84642799a312a881894dafc` | Fourteen existing modules passed, totaling 140 tests. Nine new logical tests passed, but three native permission tests failed before opening their temporary entry. The fixture omitted an explicit public-directory `chmod`, so the operator's `umask 0077` prevented the unprivileged worker from reading it. | Zero Habitat starts; complete B and entry metadata/content inventories unchanged. |
| `dea41c652734420a9f3c8e3dc901f338` | After adding the fixture's explicit `0755`, all 20 modules and 194 tests passed without skips. Admission then stopped because the original Inbox pathname contained a socket. | Zero Habitat starts; no installed-entry deployment; complete B and entry inventories unchanged. |
| `9fa718bdfc96402d9ec259b92eb30ae5` | All 194 native tests passed. Actual-B probes twice received `ECONNREFUSED`; the original socket metadata and inode/ctime remained bound and no matching kernel socket entry existed. The operator removed only that verified stale inode and restored the original endpoint as a temporary query-only service. Three enrolled Habitat visits then completed. | Exactly two entry modules replaced; one generation-7 edition and one head replacement; one requested follow-up. No pause marker or other B file was added. |

The first two failures remain separately archived. Their verdicts were not
replaced by the final success. The final source is identical to the source that
passed all 194 tests in the second attempt; the third attempt refined only its
restricted operator endpoint handling. No private ACL was widened.

### Acceptance observations

| Criterion | Result and evidence |
| --- | --- |
| Read-only Visit A | **Pass.** Identity entry recovered generation 6, the current rule, original adoption/provenance, deferral reason/receipt and earlier completed work. Before/after-admission bytes matched; no publication or opportunity registration occurred. |
| Decision and one revision | **Pass.** Visit B advanced generation 6 to 7 exactly once under a fresh operation and the bound expected head and parent rule. The effective rule became `bounded-rest-deferral-v2`. |
| Lost reply and original-operation recovery | **Pass.** Raw exchange frames show the withheld save reply, lookup and identical retry. Two save requests produced one publication and the same original receipt. |
| Identity-only Visit C | **Pass.** B used its one recorded opportunity, recovered the generation-7 rule, reason and original revision receipt without an operator-selected checkpoint, task or generation, and published nothing. Together the raw visits establish `6 -> 6 -> 7 -> 7`. |
| Original history | **Pass.** Old edition bytes, adoption and deferral receipts, original deferral reason, completed work and old rule remained unchanged. Historical reads did not reactivate version 1. |
| Original invitation reevaluation | **Pass.** The retained database, actual recipient endpoint response, original invitation/contact, terms and queue receipt matched. The separate result was `continued_deferral`; no new deferral record, acceptance or invitation was created. |
| Keep, postpone, conflicting retry and stale writer | **Pass offline; not exercised on enrolled B.** Native and real-shell controls covered these branches without changing the live choice. |
| Insufficient evidence and sticky pause | **Pass offline; not exercised on enrolled B.** Native fresh-process controls verified the durable pause after evidence restoration. No corruption was injected into enrolled B. |
| Actual roles and privacy | **Pass.** Actual-B stock BusyBox controls recorded UID/GID 981/981 and no supplementary groups. Actual-role read/write probes passed before and after. QEMU retained the separately bound KVM group and established limits. |
| Single-use starts and release | **Pass.** Exactly three actual KVM starts, three original process exits and three normal releases were independently verified. The consumed follow-up could not be claimed again; the 25-second quiet interval contained no extra start. |
| Zero new model requests | **Pass on the bound observed path.** No guest NIC, scoped gateway isolation and calibrated positive controls corroborated unchanged scored network events/counters. All nine consumed-provider ledger hashes were unchanged. This is not a global traffic claim. |
| Scoped cleanup | **Pass.** All three Habitat units/cgroups and the run runtime directory were absent. The temporary query process received its own pidfd-bound SIGTERM, exited with code 0, and removed its socket. No Habitat required forced cleanup. |
| General cognition, new acceptance/C1, payment, notification, host-loss recovery or complete host-memory reclamation | **Not exercised.** No such conclusion is drawn. |

The only changed existing B file was `head.json`; the only added B file was its
new immutable return edition. The operator's full inventory confirms every other
B object stayed unchanged. The installed-entry inventory changed only
`persistent_store.py` and `return_store.py`. The original current Inbox database
had SHA-256 `a05cd04d7d56569f95c0c702cb9572f514584ce9bbeee252b37426e07060bd99`
both before and after; its raw bytes are in the operator package. This is a
current observation, distinct from the older archived database digest.

### Final bindings and independently verified artifacts

All locations below are labels within the established restricted operator
evidence area; exact machine-local locations remain outside the repository.
Every listed archive was sealed separately and every manifest-listed size and
SHA-256 was recomputed after transfer.

| Artifact | SHA-256 | Verified records |
| --- | --- | --- |
| First attempt: `REEF-G4-Revision-Live-20261123T122904Z-e67dd206/revision-operator-proof.zip` | `fead19238d63677a41cc003f92c0b115d23a3e3db30cc6fac0db4d1de6956117` | 71 |
| Second attempt: `REEF-G4-Revision-Retry-20261123T124345Z-dea41c65/revision-operator-proof.zip` | `117c1e2c01c117c6a3af33c9a162ad1149200d27faccf47a9a395fac152b7794` | 89 |
| Final live: `REEF-G4-Revision-Endpoint-20261123T124718Z-9fa718bd/revision-live-evidence.zip` | `7ce21e982d850b611f771e0f7b2afe43ff61d5e0c57dd0f4cdefaba22dffb39e` | 100 |
| Final operator: same directory, `revision-operator-proof.zip` | `89899d818445933104a5e5706fd944ddd4916285f43c60caea152076da708d57` | 204 |

The final frozen source archive SHA-256 is
`39b9f5c38f26dc572395513692e755cc093e30a77f672153cc0a946a3fe357ef`
(212 members). The derived image SHA-256 is
`42f60ad1fd9f395f1af07796efc10ec5e3b3ada9e792b4775234b79d48072072`.
The approved binding SHA-256 is
`fe791d0251a723e4c031f883d4690731936d6349f5e5ff854f26cbf8cc330b81`;
the frozen accepted terms remain
`9fb56c3792d33bcb13c69c2d005975abf39e63eeb6de5133ab35a6c5dbd9836f`.

The revision operation is `a7dfa17fe009492ea5409b0e3f0599bb`. Its edition SHA-256 is
`3f3430fe96e6dd614f0a8986bfff850388e973b3b2336ba49996cd8ad8ee6fd8`,
head-file SHA-256 is
`5aa9628993e626c0dfbea5ad6216b942fc3d4f30ec05b02f1724493747df40f0`,
and canonical original-receipt SHA-256 is
`abc8a606182a2dd45e2089aa656f2b497bcad1fc3936ada3defad3382f6bf19c`.

The independent verifier ran from the reviewed frozen local source, checked the
exact live ZIP digest and all 100 records, and returned exit 0 with `status=pass`,
`live_acceptance.status=pass` and no remaining gates. Its stdout, stderr and exit
record are retained beside the archives. The operator exit code alone was not
used as acceptance. A separate raw-evidence audit did not import the project
verifier or use the driver summaries to decide the outcome. It independently
checked all 304 records, the full generation-1-through-7 chain, original receipt
frames, actual execution/release, privacy, network observations and stale-endpoint
cleanup. Its `independent-live-audit.json` SHA-256 is
`4021e514e9a9cd3624dbfb2b8eb243652332707458814c26fc8398320f3f8457`.

Post-run reporting updates these two repository documents;
the frozen pre-run documents and all original source/evidence packages remain
unchanged. No baseline, integrated design, decision register, H version or
B/P/Q/R conclusion was edited.
