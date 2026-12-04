# Same-outer-boot supervisor recovery: local verification results

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/RECOVERY_RESULTS.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.
> Do not run `prototypes.*` from this tree. Current registry command: `python -B -m reef.members`. The path under development is `python -m reef.brains.agent`.

> Subsequent review repairs: see [the repair report](REVIEW_REPAIR_RESULTS.md)
> for current implementation and local verification status. The observations
> below retain the original frozen-run scope and are not a live acceptance of
> the repaired source or auditors.

**Status: the local real-process milestone and independent raw-evidence audit
passed.** The tests externally terminated actual supervisor PIDs and started
new Python processes. They used real local Bash controller processes, fresh
SQLite stores, a substituted provider, and substituted local identity controls.
No Habitat, real provider, deployment, credential, expenditure, Git commit, or
push was used.

The [recovery acceptance specification](RECOVERY_SPEC.md) freezes the scope,
persistent evidence, recovery rules, and verification levels. The implementation
is in [task_recovery.py](task_recovery.py), and the independent standard-library
auditor is [verify_recovery_proof.py](../../verification/task_lifecycle/verify_recovery_proof.py). The auditor
imports no supervisor, controller, Session, adapter, or test implementation.

## Observed fault recovery

All positive paths below retained the original run/task and exact original
operation IDs. Counts are per fresh fixture, not cumulative across scenarios.

| Scenario | Actual injected observation | Recovery and duplicate-effect check |
| --- | --- | --- |
| F1: intent before dispatch | One durable cognition intent, no cognition dispatch marker, external kill | A different PID completed the original pending operation. One provider send, three starts, two original claims, completed. A concurrent supervisor was rejected by the run lock before it could add a supervisor record or effect. |
| F2: durable candidate, absent caller reply | One reservation/send and durable candidate, connector request still pending | The replacement queried the original cognition operation and adopted the matching candidate. One send, three starts, two claims, completed. |
| F2U: send without outcome | `send-return` was durable, no provider outcome; a second kill followed `original-unresolved` before its response journal | Persistent blocking survived another restart. No observation, window, checkpoint, or later task effect was added. One start, one send, zero claims, bounded `unknown`; terminal replay added no effect. |
| F3: claim, outcome, and release-record gaps | Kills after visit-2 claim, after its outcome, and after supervisor release but before window completion | The replacement started only the missing original visit, adopted and released the same guest, then idempotently completed the still-claimed original window. Three starts, two claims, completed. |
| F4: result, ACK, completion, and summary gaps | Kills after the durable result, durable ACK, durable completion, and supervisor-journal summary before its JSON read model; the read model was then truncated | Original lookups recovered each receipt without another result, ACK, or completion. The journal restored the summary file. Three starts, one send, two claims, one request/result/ACK, completed; two final read-only/replay processes added no mutating operation. |
| Guest identity mismatch | The second guest outcome was durable but its process-start identity was changed | Recovery retained `unknown`, with two starts and one claim, and started no third guest. The unresolved guest was retained for scoped review and terminated only by test cleanup after evidence capture, not counted as normal release. |
| Active outcome identity mismatch | The supervisor had not adopted the outcome and the connector unit was changed | Recovery rejected the outcome before release or another effect. Two starts, one claim, bounded `unknown`; no parallel replacement. |
| Recorded outcome identity mismatch | The supervisor had recorded the outcome and the connector unit was changed | Recovery checked identity before issuing CLOSE. The mismatched guest retained `release=NULL`; two starts, one claim, bounded `unknown`. |
| Orphan or truncated summary | A completed JSON existed without its journal row; a separate journal-backed JSON was truncated | The orphan was rejected as `summary_journal_missing` with zero starts/sends. The journal restored the truncated read model without another effect. |
| Launch without READY | A real shell process was created but could not produce READY | PID/start identity was persisted before the handshake. One actual start, zero sends, zero claims, bounded `unknown`; no normal-outcome or zero-effect claim was fabricated. |
| Changed request under an original operation | The pending cognition arguments changed after the original candidate was durable | The original receipt was not treated as a match for changed arguments. Recovery retained `original_operation_conflict`, one send, no second send, and no later effects. |
| Revoked after kill | Cognition authority was revoked before the replacement process started | Read-only takeover remained available, but the original mutating dispatch was rejected. One start, zero sends, zero claims, bounded `unknown`; no provider reservation was created. |
| Revoked after claim | Visit 2 was claimed but authority was revoked before launch | The claimed-but-unstarted visit was not counted as a B start. One actual start, one claim, zero sends, bounded `unknown`; supervisor and connector records remain distinct. |
| Deferred / declined | Each terminal branch ran once and was reopened in a second process | One decision, one normal release, zero provider sends, zero windows, and no new effect on replay. |

Every injected kill used the test harness's `Popen.kill()` on the supervisor,
not an exception, a same-process object rebuild, or a thread. `Popen.wait` and
the recorded nonzero exit confirmed termination. Replacement PIDs and process
start identities were distinct. The audit independently reconstructs these
facts from the harness log and supervisor journal.

## Native Habitat and real-provider recovery

**The integrated native experiment and its independent live audit passed on
2026-11-25.** The run was `8950c9abaa740b531be7578d67465ce5`, task
`73ab36b192b3ec8ba9613a245415266d`, and outer boot
`60708b3e-6357-41ea-8444-c8e5717fe82d`. The frozen execution source inventory
contained 197 files with aggregate SHA-256
`71de14d5bab27431bccba6f361861131575059af87555c93a767ac356c9664d2`.
The sealed proof remains on Reef for the original bounded retention. The
independent audit used [verify_live_recovery.py](../../verification/task_lifecycle/verify_live_recovery.py) and
reported `status=pass`, `scope=native-habitat-live-provider`, and no pending
gates.

The driver externally killed ten actual supervisor PIDs and started twelve
independent supervisor processes, including final completion and terminal
replay. No old supervisor memory or operator-written checkpoint was used. A
separate connector and the outer OS, disk, and existing native services stayed
available throughout.

| Fault point | Actual observation and recovered result | Duplicate-effect check |
| --- | --- | --- |
| F1: intent saved, dispatch undetermined | Durable cognition intent existed without a cognition dispatch marker. The next PID dispatched the original pending operation. | One original cognition dispatch and one provider submission; no replacement run or operation. |
| F2: real candidate saved, caller reply absent | A real provider outcome was durable while the dispatch and connector replies were absent. The next PID used the original cognition lookup. | One reservation, one `send-enter`, one completed TLS write, and no resubmission. |
| F3a: first outcome, release undetermined | The first guest outcome was durable but release was absent. Recovery checked identity, state, and control before releasing that guest. | No parallel substitute; the same QEMU PID and boot exited normally. |
| F3b: original claim, launch undetermined | Visit 2 was claimed with only the first guest started. Recovery used the original launch operation. | No new window or grant reset; only the missing original visit started. |
| F3c: second outcome, release undetermined | The second guest outcome was durable before release. Recovery adopted and released that same guest. | No third parallel guest; one original visit-2 outcome and release. |
| F3d: release recorded, window unfinished | Supervisor release was durable while the original window remained claimed. The next PID completed only the original window. | No second claim, release, or replacement completion identity. |
| F4a: result receipt, caller reply absent | Result was durable during visit 2 before its caller response. Original lookup recovered the receipt. | Exactly one result message and one delivery record. |
| F4b: ACK receipt, WAL response absent | A's ACK was durable before its WAL response. Original lookup recovered the ACK. | Exactly one ACK and no second sender invocation. |
| F4c: completion, guest reply absent | Completion was durable before the guest response. The original receipt was replayed. | Exactly one completion record and no later task effect. |
| F4d: journal summary, read model absent | The summary journal existed before its JSON read model. A new PID restored the identical file, and a further terminal replay returned it. | No new operation after completion or terminal replay. |

All three real B guests used actual UID/GID isolation, KVM, the enrolled image,
authenticated guest boots, and their original units. Their QMP UUID/name,
paused-before-start and running-after-start states, empty block-device list,
cgroup limits, and foreign-transport denials were independently reconstructed.
Each original guest released normally, with pidfd exit, successful management
state, and final unit cleanup. No QEMU execution remained at close.

The single OpenAI `gpt-6-luna` request returned HTTP 200 and the candidate
`{"operation":"compare"}`. Recorded usage was 63 prompt tokens, 8 completion
tokens, and 71 total tokens. The provider response, request bytes, TLS
identity, send-enter/send-return records, and candidate provenance match. This
is one bounded exchange, not evidence of another model, a provider-side
spending cap, or a complete billing statement. The provider credential file
was removed and no credential or authorization header was retained.

The final task was `completed`, with three B starts, two original claims, one
provider submission, three messages, and sixteen private task records. Native
preservation checks found no change to source, enrolled state, entry, head,
rule, account, or image bindings. Full native, Habitat, provider,
original-operation, guest-reconciliation, resource-ceiling, functional,
sealed-source, and real-supervisor-restart gates passed.

Independent tamper controls on resealed copies of this proof also rejected a
missing supervisor kill, a forged second TLS write, a changed guest boot, and
deletion of the original `A:request` dispatch. These mutations were confined
to disposable copies; the original proof was not modified.

### Evidence repair without re-execution

The first evidence-capture attempt stopped on a duplicate quiet-observation
copy. Capture was made idempotent by comparing existing bytes and logical
SQLite contents, while the original quiet observation was retained at its
actual proof location. Historical read-only capture was separated from
current effect authority: it is valid only within the original retention and
can request only the closed execution report, never start, dispatch, or
release. No task, Habitat, provider call, grant, or window was repeated to
repair evidence.

The auditor was also corrected against the raw records for unified A
messaging operations, systemd default-root identity, automatic collection of
successful supervisor units, launch-time journal scope, bootstrap consumption
within launch acceptance and authenticated guest start, and the three-field
`G4 RECEIVED` frame. Offline structural review used a downloaded proof for
diagnosis only. The decisive native audit then ran on Reef in the original
outer boot and passed all gates.

Earlier attempts `bf86a7cb95f145439ad24fb45d975bd0`,
`877ade1d8f69a3ecce07711a4a4bbaf8`, and
`da5990d234fbc595d8f8f8d5800e9de2` remain separate failed evidence, not
accepted recovery. None had a provider reservation or submission. The first
hit live grant-path and release-control defects, the second stopped at the
driver's systemd identity admission before a B start, and the third reached
F1 before the driver excluded its own current PID and timed out after one B
start. They were not continued with rewritten manifests or replenished grants.

## Verification performed

The targeted runs used:

```sh
python -B -m unittest prototypes.capabilities.test_task_recovery -v
python -B -m unittest prototypes.capabilities.test_verify_recovery_proof -v
```

- **18 recovery and terminal controls passed**. This count includes F1, F2,
  F2U, F3, F4, three guest-identity controls, request conflict, two revocation
  controls, unresolved launch, defer, decline, orphan-summary rejection, exact
  response-byte replay, current grant-time validation, and current outer-boot
  observation validation.
- **16 independent auditor controls passed**. They include a
  valid sealed proof and rejection of a missing kill, duplicate provider send,
  duplicate original dispatch, duplicate guest process identity, changed guest identity, changed preservation,
  changed summary, changed frozen supervisor source, changed authority,
  changed provider raw response, post-completion history, missing guest frames,
  missing permission metadata, and verification-label promotion.
- The current Reef combined run discovered **247 tests: 246 passed, one
  platform skip, zero failed**, in 117.892 seconds. This includes the original
  controller, permission, history, messaging, release, cleanup, recovery and
  independent-audit regressions. Local Windows runs use the same discovery;
  platform-specific skips are not counted as native passes.
- Static compilation of the new Python modules passed. `git diff --check`
  passed. The final publication verifier checked 598 original files, 287
  original Markdown snapshots, 311 original non-Markdown files, and 6,757 links
  across 391 current Markdown files with no failures. No debug markers or
  repository-local proof directories were retained; test stores and proof
  packages were created in temporary directories and cleaned.

The independent audit verifies sealed source bytes against both inventories,
current authority and outer-boot observations, real process kills, original
operations and request digests, raw READY/CHALLENGE/BIND/REQ/RES/DONE frames,
normal releases, original wake-up completion, provider request/response bytes,
message receipts, exact task history, and terminal-summary journal equality.
It distinguishes completed from bounded `unknown` outcomes rather than
requiring every fault to complete.

## Review findings closed during implementation

The initial implementation was not accepted on its first successful scenarios.
Independent reviews then found and prompted regression controls for: effects
continuing after an unresolved lookup, unknown-summary replay, release before
window completion, active-outcome identity checks, original-request content
binding, frozen-source verification, raw guest-origin frames, post-terminal
history, provider raw bytes, authority bindings, and real grant-time checks.
Additional controls cover persistent blocking across a second crash,
journal-only and truncated summary recovery, orphan-summary rejection, explicit
store locators including both journals, Windows outer-boot observations,
installed/failed/grant permission metadata, defer/decline audits, and exact
response-byte replay (`1` versus `1.0`), unstarted-claim and unresolved-launch
accounting, and mandatory permission metadata. All of those controls pass in the targeted runs
above.

## Remaining limits

- The local scenarios remain **local substituted process evidence**. The
  integrated Reef run separately establishes native Linux account, KVM/Habitat,
  and one real-provider exchange in the same outer boot. It does not turn the
  substituted local controls into additional native evidence.
- Live F2U, active/mismatched-guest, revocation, and unstarted-claim controls
  were not repeated with another paid provider submission. Their real-process
  results above are local substituted evidence. Live unknown was not claimed
  as a separate Habitat/provider result.
- The connector is a required surviving per-run transport process. Its HMAC
  file and journal are local fixture mechanisms, not a production identity
  system, cross-run credential store, or central private-state database.
- Windows outer-boot evidence uses boot-time/uptime observations with a small
  scheduling tolerance; Linux uses the proc boot ID. Clock manipulation or an
  uncertain observation stops recovery. No host reboot was performed.
- Process-start identity checks cover the tested Windows and Linux paths.
  Power loss, disk rollback/loss, connector loss, outer-host loss, cross-host
  recovery, covert clones, and automatic retention deletion are outside scope.
- Installed-entry and failed-record preservation applies to the included
  synthetic inventories, not a fresh inspection of the historical live Reef
  installation. Enrolled generation-7 bytes and original grant terms are also
  preserved in each fixture.
- No historical grant was replayed, and no additional Habitat/provider
  experiment was performed after the accepted run. Earlier failed attempts
  remain separately identified rather than accepted recovery. Any new native
  or live recovery experiment needs a separately reviewed plan, current
  bindings, and explicit approval.

## Reproduction

From the project root, with an existing local shell and no external service:

```sh
python -B -m unittest prototypes.capabilities.test_task_recovery -v
python -B -m unittest prototypes.capabilities.test_verify_recovery_proof -v
python -B -m unittest discover -s prototypes/capabilities -t . -v
python -I -B tools/verify_publication.py
```

To audit one retained local proof directory without importing runtime code:

```sh
python -I -B prototypes/capabilities/verify_recovery_proof.py PROOF_DIRECTORY
```

For a retained native proof, run the same entry from the frozen project root
on Reef in the original outer boot, setting `REEF_REMOTE_PROOF` to the retained
proof directory. The native gate intentionally requires that current host and
connector binding; a downloaded offline review is not a native pass.

```sh
python -B -m prototypes.capabilities.verify_recovery_proof "$REEF_REMOTE_PROOF"
```
