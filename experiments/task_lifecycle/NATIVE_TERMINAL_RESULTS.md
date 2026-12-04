# Independent terminal rule implementation and verification

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/NATIVE_TERMINAL_RESULTS.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.
> Do not run `prototypes.*` from this tree. Current registry command: `python -B -m reef.members`. The path under development is `python -m reef.brains.agent`.

Status: a separately authorized fresh native matrix **passed both defer and
decline, with all eight independent gates passing for each case**. Each used
one B Habitat and zero provider requests, retained one terminal decision, added
no replay effects, and released normally. Scoped cleanup completed.

The first matrix remains failed/partial: its original defer audit passed seven
gates but failed preservation, and decline was not started. Its unchanged defer
proof later passed a corrected read-only audit. Those two historical records
are preserved separately from the new successful two-case execution.

The [specification](NATIVE_TERMINAL_SPEC.md) defines the acceptance boundary.
The [native plan](NATIVE_TERMINAL_PLAN.md) records the bounded two-case execution
contract. The user explicitly authorized two additional starts for the fresh
pair, giving three actual B starts across the failed first attempt and the
successful pair. Total provider requests remained zero. This profile creates
no provider grant and requires no API key.

## Implementation scope

The independent rule format binds choice, text, version, and fresh run/task/scope
through recomputed canonical hashes. It preserves the enrolled generation-7
entry and uses the same guest controller for both terminal branches. Native
rule reads require observed B identity, while explicit A/Core denial requires
normally completed workers rather than transport failures.

The terminal run profile admits one original bootstrap guest per case. A guest
decision records `deferred` or `declined` and allows no model reservation or
submission, wake-up window or claim, result, or acknowledgement. Coordinator
re-entry through fresh identity-worker Sessions checks durable terminal state
before another A request or B start. The native execution CLI refuses reused
output/state/bootstrap identities; no separate CLI-process recovery is claimed.
Missing, changed, or conflicting evidence cannot authorize a replacement effect.

The independent audit profile checks sealed source and external approved
binding, canonical rule content, raw guest-origin calls, native identity,
decision/readback, zero downstream effects, durable replay, normal release,
scoped cleanup, and unchanged enrolled/installed observations. Historical
substituted terminal proofs retain their original acceptance boundary.

## Verification record

The parallel [provider diagnostic change](PROVIDER_DIAGNOSTICS.md) adds bounded
phase timings and allowed error fields to the existing OpenAI and DeepSeek
senders. The documented client request-ID header is sent only to OpenAI;
DeepSeek retains local correlation. Existing reservations and one-send behavior
remain intact, and optional independent checks preserve legacy evidence.

The complete Windows capability suite ran **318 tests in 462.273 seconds:
311 passed and seven skipped**. This run includes the completed terminal work
and initial provider diagnostics; it occurred before the final provider-deadline
correction described below. The skipped methods are four `NativeEndpointTests`
requiring Linux root, one native-identity `TaskMemory` control requiring POSIX,
and two new `NativeIndependentRuleTests` requiring Linux root. The later frozen
Linux preflight executed and passed all seven controls skipped on Windows.

The terminal additions contribute 39 methods to that suite: 14 independent-rule
controls, nine admission/coordinator controls, five integration controls, and
11 independent-audit controls. Thirty-seven passed and the two Linux-root rule
controls were skipped. They cover both terminal choices, canonical binding
tampering, duplicate fields, conflicting original decisions, lost replies,
revocation, durable coordinator re-entry, zero downstream effects, full proof
gates, and resealed evidence contradictions.

The earlier targeted diagnostic/provider-audit command passed all 62 tests
locally. Final review then found that the global deadline's `TimeoutError` could
be caught as an ordinary address-connection failure, allowing the next resolved
address to be tried after deadline expiry. The correction uses a dedicated
deadline exception, retains the original `TimeoutError` outcome classification,
closes the attempted TCP connection, and refuses another address or HTTP send.
Its regression retains the consumed reservation and confirms that original
operation replay does not send again.

After that correction, the focused diagnostic/provider-audit suite passed
**all 63 tests in 32.175 seconds**, with substituted DNS, sockets, TLS, HTTP
responses, and the sender timer. That Windows full suite was not repeated after
the correction; the subsequent frozen Linux full suite included it. No real
provider request was performed, and the historical TLS EOF's external cause
remains unproven.

The authorized Linux-root preflight then ran the frozen source's complete
**319-test suite in 131.502 seconds: 318 passed and one skipped**. The skip was
`test_task_memory.TaskMemoryTests.test_anchored_missing_binding_retains_pause_after_restoration`,
whose unprivileged-worker contract does not run under root. It had passed on
Windows. This Linux suite passed before the native audit exposed the separate
preservation-check defect below; passing tests did not establish native acceptance.

Independent review identified one Standards-axis and three Spec-axis terminal
findings, all repaired before the full suite: account for every native worker
including the coordinator's fresh read; bind the relay transcript to the
original native serial stream; validate worker command/source bindings; and
refuse recovery of a persisted choice that contradicts the approved rule.
The separate global-deadline correction above is a fifth, later diagnostic
finding and passed its focused regression. These five findings were closed
before native execution. The subsequently observed preservation-check defect
was corrected and verified separately, as recorded below; it does not change
the first matrix's failed/partial verdict.

Publication verification passed for 598 protected original files, 410 Markdown
documents, and 7,513 repository link targets. The three new H85/H85/H70 reading
archives preserve all original text except their explicit archive note and
rebased relative links; an inverse transformation matches their Git originals.
Shared baseline H20, numbered register records, and integrated sections 1–69
are unchanged. The tracked diff's whitespace check passed.

Tests using generated native-shaped evidence establish verifier behavior only;
they do not establish actual-account or KVM execution. The native observations
below record a failed/partial experiment and a separately accepted fresh pair,
not an upgrade of those fixtures.

Commands are run from the project root:

```sh
python -B -m unittest discover -s prototypes/capabilities -t . -v
python -B -m unittest prototypes.capabilities.test_task_rules prototypes.capabilities.test_task_live_terminal prototypes.capabilities.test_task_terminal_integration prototypes.capabilities.test_verify_native_terminal -q
python -I -B tools/verify_publication.py
```

## First native matrix: failed/partial

The user authorized SSH execution of the two bounded cases and publication only
after native acceptance. The current execution reference was
`user-authorized-native-terminal-2026-11-29-c05af723d08946b29882f657546f67bb`.
No historical bootstrap or provider grant supplied authority.

| Binding | Recorded value |
| --- | --- |
| Matrix | `c05af723d08946b29882f657546f67bb` |
| Outer boot | `11466092-1c8f-4a16-929d-78e04e96e93e` |
| Frozen source | 221 files; SHA-256 `627a056b09437b46f501b4432b4d2ccd6a72cd048835925d6af458535d983522` |
| Source archive SHA-256 | `21585e32a17a82654cc28d6c2be2989f2a02443aba4bc17b6495f0df307e3c27` |
| Defer run / task | `337fe865ca514d6e85f0758787c8ee7a` / `8980f6c656fa41e080597bb7178d3850` |
| Defer bootstrap | `8e9554a7a4464f669613f55a73801f3b` |
| Defer approved-binding SHA-256 | `901bb43a783c5ff17c35a6e49056140f6d09ae285af5e1f1cf36136f68b5e70c` |
| Prepared, unstarted decline run / task | `6dc5021e8e78492b8246258805a164d1` / `8bcbba7a10764f0c99db594198a80981` |
| Unused decline bootstrap | `aaa81b69c2064d4992636dd5d623b0dc` |
| Decline approved-binding SHA-256 | `b1f24d9bc83dc77ece28b2123bd01612b53b66c26ede4fa2d2dfd45f8b3af2de` |

The defer driver reported `observations_complete`, `state: deferred`, and one
start. The independent audit passed `sealed_source`, `rule_binding`,
`functional`, `zero_effects`, `terminal_replay`, `native_identity`, and `habitat`.
It failed `preservation`, returning `status: fail`, null accepted scope/task
state, and `Missing or malformed raw evidence`. A successful driver summary is
not full acceptance. Decline was not launched after that failure.

The failure was traced to a `KeyError` on `writes_paused` while checking the
enrolled entry's successful `ready` reply. That real response omits the field;
the independent-rule document has a separate explicit field contract. The
generated native-shaped fixture had incorrectly added `writes_paused: false`
to the enrolled success response, hiding the mismatch from local tests. The
original failed verdict and generated-fixture defect remain recorded even
after the separate correction below.

The exported package's **315 original members plus its export manifest** were
verified after collection. The archive SHA-256 is
`3f6ec66e134cbf7415350cebfa8d7aadae7c17b72b9b1534986bb4d573617155`.
The retained external collection contains `evidence/operator/reviewed-packet.json`,
the original audit output `evidence/operator/004-defer-independent-audit.stdout`,
the two approved bindings, and the sealed defer proof. These are paths within
that external collection, not repository links. Source digests above describe
the executed frozen snapshot; subsequent result-document updates do not change
that snapshot or its historical claims.

The original defer guest released normally. Its scoped runtime, unit, and
cgroup were observed absent. Source, state, grants, and proofs remain retained
to preserve the failed attempt; operator-success cleanup for the matrix was
not executed. No automatic retry, extra B start, or provider request
followed the audit failure.

## Corrected-auditor read-only reanalysis

For the enrolled successful `ready` view only, the auditor now permits an absent
`writes_paused` field; when present, its value must be exactly `false`. A paused
or malformed flag is still rejected. The independent-rule document retains its
separate strict schema and still requires an explicit `writes_paused: false`.

The fixture now uses the actual enrolled response shape. New controls first
reproduced the seven-gate pass/preservation failure and then verified the narrow
correction, including paused and invalid-type counterexamples. The auditor
module passed **all 13 tests in 4.285 seconds**, with no skips. The original
auditor SHA-256 is
`00b5ea2edeb39c05b6ac39b4ec26eb2714f9d3d1832192e3acc03df7ff8ea50b`;
the corrected auditor SHA-256 is
`a9d7f0a3571926f8db4882672115d19a61935c5ba33c3d01393777b177f9de29`.

A separate read-only audit of the unchanged original defer proof, using its
original externally pinned binding digest, returned `status: pass`,
`scope: native-habitat-no-provider`, `task_state: deferred`, all eight gates
true, and no errors or pending gates. All 315 exported original members were
verified unchanged before and after. The retained supplemental report is
`local/corrected-auditor-defer-reanalysis.json` within the external evidence
collection, with SHA-256
`8090a2d528b9d0153e46abca5fd4f65c759f2beba6f36688e1af08726dac737d`.

This is corrected-verifier analysis of one existing execution, not a new native
run, execution of decline, replacement of the original failed audit, renewal
of authority, or acceptance of a fresh complete pair. It added zero Habitat
starts and zero provider requests. The first matrix remains failed/partial.

## Fresh native pair: passed

The user explicitly approved two additional B starts for a new complete pair,
with zero provider requests. Its current execution reference was
`user-authorized-native-terminal-2026-11-29-c21ab54edbc647f6a6ecfba1e16eb3ed`.
Fresh run, task, bootstrap, rule, and approved-binding identities were used;
the consumed original defer bootstrap and the first matrix's unused decline
binding were not resumed.

| Binding | Recorded value |
| --- | --- |
| Matrix | `c21ab54edbc647f6a6ecfba1e16eb3ed` |
| Outer boot | `11466092-1c8f-4a16-929d-78e04e96e93e` |
| Frozen source SHA-256 | `0c77bf3d525bf3adae2b769e291b62b8c1f4001906267bc860e68f730c77cfc7` |
| Source archive SHA-256 | `10e150aaf24b1da72e93e47435e2518a7b4d7fe4770cea211f70c6550b226210` |
| Defer run / task | `cef8dde2b2dd4fcea964e64f3c979cea` / `19882b76624d41248cd5868f92738f47` |
| Defer bootstrap | `06c6c1457c8b45e39e1a12fb82200bcf` |
| Defer guest boot | `5014f3e3-11f5-48c4-a2fe-15cb23eb0a35` |
| Defer approved-binding SHA-256 | `312997a9fc092a26da6df384226354b4d9c89ee8368ffdbb45d54fc4e6c5c07f` |
| Decline run / task | `1c907c09464247e0bd63df5589914783` / `26ea48bfbb0c4832a8f24b38562a96c3` |
| Decline bootstrap | `e127e948ccca4c77b2a8fb579180ad3a` |
| Decline guest boot | `a9d670b9-1501-4f16-bb57-a45a82497831` |
| Decline approved-binding SHA-256 | `3e6505efded757b221dab14a5052d70ecc43e19e620cf18b8fb8b5aaf786f9e2` |

Before either guest started, the corrected frozen source's Linux-root suite ran
**321 tests in 130.762 seconds: 320 passed and one skipped**. The sole skip was
the same unprivileged-worker `TaskMemory` control identified above; all seven
controls skipped on Windows passed. This full run includes the global-deadline
correction, the actual enrolled-response shape, and the two new preservation
regression methods.

| Case | Independent result | State | B starts | Provider grants / reservations / requests | Windows / claims | Results / ACKs |
| --- | --- | --- | --- | --- | --- | --- |
| Fresh defer | PASS, 8/8 gates | `deferred` | 1 | 0 / 0 / 0 | 0 / 0 | 0 / 0 |
| Fresh decline | PASS, 8/8 gates | `declined` | 1 | 0 / 0 / 0 | 0 / 0 | 0 / 0 |

Both audits returned `scope: native-habitat-no-provider`, with all
`sealed_source`, `rule_binding`, `functional`, `zero_effects`, `terminal_replay`,
`native_identity`, `habitat`, and `preservation` gates true, and empty errors
and pending lists. Each proof binds the actual guest's authenticated requests
to the canonical independent rule, original A request, sole private decision,
and complete terminal readback. Enrolled generation-7 and installed-entry
observations were unchanged.

Each coordinator re-entry returned the original terminal state with `starts: 0`
and `replayed: true`. Before/after inventories retained memory version 1 and its
same head, one original request message, zero windows, no provider artifacts,
and one original start. The quiet observation added no execution. Both original
guests released normally.

The downloaded successful export contains **622 original members plus its
export manifest**, all verified against their recorded hashes. Its archive
SHA-256 is `a9f99ed91e2d02468f5a8d2a63fa2126763b1430941c781d913fe38c0a4327cc`.
The external collection retains `evidence/operator/reviewed-packet.json`,
`evidence/operator/001-native-suite.stderr`, both approved bindings and proofs,
and the original audit outputs
`evidence/operator/004-defer-independent-audit.stdout` and
`evidence/operator/007-decline-independent-audit.stdout`.

An independent offline review reran both audits with their original external
pins and matched each original native audit field for field. All 622 exported
members remained unchanged, and all 221 captured source files matched their
inventory. It independently confirmed the two distinct guest boots, one
request and one decision per case, zero downstream effects, and zero-start
coordinator replay with unchanged before/after state. The supplemental report
`local/independent-offline-pair-review.json` has SHA-256
`245dbcff2e83471edae774fea4f346781d53c52218405cdbb24c83e56cb43593`.

After both accepted audits, operator cleanup independently observed both
original processes, units, cgroups, and scoped runtimes absent and removed the
successful frozen source directory. Root-owned evidence, task state, and grant
records were retained. The supplemental `local/cleanup-result.json` records
these observations outside the sealed export. The first failed matrix's source,
state, grants, and proofs remain preserved. The local credential handoff
directory was removed after the relay exited normally. Subsequent publication changes
update documentation only; the executed runtime, tests, and auditor remain the
new frozen versions.

Across the two terminal matrices there were **three B starts and zero provider
requests**: one original failed-matrix defer and the explicitly authorized new
pair. This success does not relabel the first failure or the corrected read-only
reanalysis, and it adds no real-provider diagnostic experiment.

## Historical preservation and remaining work

The original native recovery negative matrix remains failed/partial. Its three
passes and the separately authorized fresh REVOKED_CLAIM pass keep their
original bindings and limited refusal/preservation claims. No old grant or
failed execution is reused for this milestone.

The historical controller run already completed `sum(17,29) = 46` with its exact
acknowledgement. This new milestone addresses independent terminal branches.
The independent terminal-rule milestone now has complete bounded native evidence
for both choices. The first failed/partial matrix and its separate corrected
read-only audit retain their original classification. The next design work is
a separately specified rest/event-delivery contract and broader task inputs,
with independent evidence checks retained throughout.
Terminal deferral promises no later wake-up and creates no collaboration
commitment. Broader task inputs, rest/event delivery, connector or host loss,
automatic retention erasure, and fair admission remain separate work.
