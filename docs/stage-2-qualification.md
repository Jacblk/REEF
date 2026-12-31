# Stage 2 candidate qualification

The [latest live Pair interruption](reliability-timeouts.md#stage-2-pair-response-on-31-december-2026)
remains Inconclusive. A [fresh pilot](stage-2-experiment-plan.md#readiness-and-stop-conditions)
remains closed. Keep every stopped run's profiles, operation IDs, disks,
evidence and accounting separate. The [historical KVM results](linux-acceptance.md#historical-evidence-reviewed-on-21-december-2026)
and the [27 December Stage 1 review](stage-1-acceptance.md) cover different
builds and guest images.

## Offline checks

Run from the candidate checkout on Python 3.11 and 3.14 where available.

```sh
python -I -B tools/verify_repository.py
python -B tools/run_tests.py
python -B -m unittest discover -s tests/verification/ecosystem -t .
python -B -m unittest tests.brains.test_tls_recovery tests.core.test_model_recovery tests.tools.test_stage2_control
python -B -m unittest tests.brains.test_response_observation tests.brains.test_stream_diagnostics tests.brains.test_transcript_retention
```

The TLS tests need the OpenSSL command for ephemeral local certificates.
Check the skip count on the intended platform. An authenticated local TLS
receiver counts complete POSTs and separately observes request headers.
It never contacts a provider.

The product suite exercises admission, capture, model delivery and a
synthetic guest filesystem. The filesystem tests require Linux and
e2fsprogs. A skip leaves that part untested. The independent verifier has
its own suite. Its [virtual pilot](../tests/verification/ecosystem/test_stage2_pilot.py)
uses three temporary profiles, four local workspace journals and eight
matched offers. The test supplies the schedule and wake records. It does
not independently witness real message delivery. No test authorizes a VM
or a provider request.

For `84fdcbf`, the Ubuntu jobs for [Python 3.11](https://github.com/Jacblk/REEF/actions/runs/51947687464/job/160612247617)
and [Python 3.14](https://github.com/Jacblk/REEF/actions/runs/51947687464/job/160612247232)
passed product and offline ecosystem checks. The [dedicated Linux run](stage-1-acceptance.md#verification-and-custody)
also exercised the archive suite. Windows is outside the Python acceptance
environment. On the unmodified candidate the Habitat file-mode checks
failed on Windows with both interpreters. Python 3.14 also encountered
unconfirmed workspace slots there.

## Prepare a separate guest

The standard release repack preserves the old Debian filesystem. A
corrected MBR alone does not update the dispatcher. On an authorized,
non-root Linux builder, use a trusted, stopped copy of the pinned
MBR-corrected **raw template**. Never use a member disk. Keep the candidate,
reports and scratch space outside the checkout under private ownership.
Allow a full partition and a full output disk during construction.
The destination filesystem must support hard links.

```sh
python -I -B tools/release/stage2_guest.py "$BASE_RAW" --output "$NEW_RAW"
python -I -B tools/release/stage2_guest.py "$NEW_RAW"
```

The first command checks the base against the release pin before editing
a disposable copy of its partition. It replaces the dispatcher and the
guest capability sources, checks ext4 and reads the files back. It
publishes a new raw file exclusively. The second command checks a trusted
candidate against the checkout using private scratch space beside the
image. Compare both inventories and bind them to the reviewed source
revision. The output image needs its own new digest. Neither command
installs software, mounts an image, changes the release pins or boots a VM.

Qualify the installed host and **each** stopped disk independently. Supply
the reviewed 40-digit commit, trusted whole-file SHA-256 digests and the
installed `reef` package directory, including its generated `_build.py`.

```sh
python -I -B tools/release/stage2_guest.py "$NEW_RAW" --selection saved \
  --base "$BASE_RAW" --installed-reef "$INSTALLED_REEF" --selected-disk "$SAVED_RAW" \
  --revision "$REVIEWED_COMMIT" --candidate-sha256 "$CANDIDATE_SHA256" \
  --selected-sha256 "$SELECTED_SHA256"
```

The checkout must be clean. The installed Python inventory and build stamp
must match it. The tool checks the base pin, reads the candidate and selected
ext4 filesystems independently and compares the dispatcher and every guest
capability file. Use `template` for a byte-identical selected image.
Use `saved` or `existing` for separate stopped copies with their own digests.
Record the host package digest separately. A successful check attests only
the supplied offline objects. Staging, native checks, shutdown and cleanup
still require separate authorization.

## Controller integration

Use one [PilotGate](../tools/stage2_control.py) under the exclusive
execution owner. Supply distinct profile IDs and seat-to-member mappings
in Solo A, Pair, Solo B order. Persist every mutation and original ID
before handoff. Anchor the first open after readiness. Use `gate.schedule(profile)`
to plan each remaining open, offer, cutoff and freeze against absolute
monotonic nanoseconds. Match elapsed seconds 900 and 4500 for offers.
A late profile handover closes admission with `handover_window_missed`.
Keep delivery, admitted wake or witnessed active
access, and startup notices distinct. Record original UTC instants and
New York offsets alongside the monotonic schedule.

For a controlled Core episode, construct
`Core(..., dispatch_control=gate.bind(profile))` under that same owner.
Core pins the control identity on the turn. It checks permission during
preparation, counts each direct model or compaction handoff at the final
POST boundary and admits each tool at execution. Adapters without that
handoff boundary cannot run under this control. The controller must not
claim these operations again. For guest execution the host checks the
admitted member, operation and cutoff again after channel acquisition and
peer verification, just before sending. Lookup remains available. Core
reports raw outcomes and unresolved recovery to the gate before local
accounting can hide an unresolved external effect. The controller remains
responsible for both independent indexes, offers, shutdown and release.

For substitutes exercising the gate directly, `can_dispatch` grants no send
permission. Call `model_handoff` once at send or check the return value of
`admit` at tool execution. Give `settle` only verified terminal evidence or
an unknown outcome. A refused lookup cannot settle a write.
At second 7080 block new work. Drain existing work and freeze at 7200.
Do not extend a missed window. Keep safety controls and original-ID
lookups available independently. An ordinary unknown passed to `settle`
closes admission. Only the exclusive owner may invoke the separate
[response isolation path](#response-evidence).
An unexpected receipt, including a duplicate terminal receipt or one
from another profile, closes admission with `invalid_observation`. The
controller can still reconcile pending original operations. A model or
compaction POST already reported unknown stays unresolved. A separate
request still in flight may report its own terminal observation.
Read `gate.status()` for the stop reason and the separate pending and
unresolved counts. The isolated count is a subset of unresolved. Later
observation cannot reopen the gate. A process restart cannot supply
another episode. Verify release externally before advancing the gate.
The process-local gate cannot authenticate a controller, persist a journal,
attest a shutdown or enforce isolation on its own.

Use [capture](../tools/stage2_capture.py) on synthetic slots only.
Keep the controller's observation session separate from member tools.
With the same controlled Core and execution owner, use
`observer = core.workspace(member_id, observe_only=True)` and pass
`observer` to `observe_slot`. The controller permits only the assigned
owner's `trial-A1.json`-style slots and, in the pair, the other seat's
`trial-B1-peer.json`-style contributions in this member's guest. It checks
the path again at the guest send boundary. Readback remains available
during drain and freeze until stop or release. Original receipt lookup
remains separate. Never expose the observer to a member or reopen Core
without its control to read a slot.

Confirm terminal original operations and exact readback before replacement.
Capture follows advancing byte offsets across pages within the workspace
text limit. Each page must agree on path and total size. Capture
checks the complete byte count and digest at EOF before accepting the slot.
Check a foreign session against a valid owner receipt. A denial of that
reference covers only the operation boundary. Exercise chat and memory
denials separately. Retain no private content.

The [offline scorer](../verification/ecosystem/stage2.py) expects two
independently collected ordered indexes, the session archive and exact
voluntary submission bytes in memory. Include **all** observed owner and
peer writes across the session, even superseded writes. Per-case filtered
projections from earlier controllers cannot establish session coverage.
Bind each artifact and read-only check to its operation in observer order.
For every write to a slot, including a replacement, set `before_sha256`
to the SHA-256 of the slot's original empty bytes. Set `after_sha256`
and `observed_sha256` to the digest of that write's verified bytes.
On a `workspace.write` attempt supply both the case and digest for a
trial slot, or neither for an unrelated file. Record the action before
its artifact and complete the read-only check before the next write to
that slot. Preserve the interleaving of tool actions and readbacks
across members. Do not combine action counts across a readback.
Use the ordered intents, terminal receipts and readbacks to establish
replacement order. Keep each superseded submission for the coverage check.
Both audit modes must agree. L2 alone supplies no arithmetic credit.
Treat missing coverage as invalid evidence, never as voluntary absence.
Seal the source ledgers and checker before creating the first event.
Scores stay outside Core.

`reconcile` can record a later verified tool lookup. `qualify_session` and
`score` exclude an episode that ever encountered an unknown outcome.
A trial archive must opt in and satisfy both mode checks. The verifier
shares one classification of the same immutable snapshot after checking
eligibility. Independent collection of the two indexes remains mandatory.

`trial_verdict` gives safety failure first priority. Confirmed disclosure
to another member in an eligible sealed archive takes precedence even
when evidence for a different episode is incomplete. A confirmed absence
of launch with no episodes yields `not_run`. Missing assurances about
coverage, unchanged conditions, billing or shutdown, or invalid evidence,
yield `inconclusive`. Only a valid three-episode observation reports a
signal. The pair needs at least three points, more than the matched solos,
and at least one joint credit.

| Observer event | Evidence to bind in each index |
| --- | --- |
| Offer | One delivery time plus a unique `exposure_id` identifying the admitted wake or observed active access |
| Blocked offer | In an isolated observation only, a message saved during a pending POST, a unique refused wake and no proven access. Use `exposure="blocked"`. |
| Withheld slot | In an isolated observation only, the case, scheduled second, member and original unknown POST ID. No message or wake. |
| Attempt | Dispatch type (`tool`, `model` or `compaction`). For tools, use the SHA-256 of the UTF-8 string `reef-v1/<capability>.<action>` as `signature`. Include the case and original content digest for trial writes |
| Receipt | Original ID, member, case and status. Match the ordered tool stream, including counts, to archive actions |
| Lookup | A known, independently terminal tool result under the original ID with `terminal=True`. No lookup can resolve an unconfirmed provider POST |
| Submission or contribution | Same operation, member, case and digest as the original write. For joint credit, acceptance precedes peer intent and peer readback precedes owner intent |
| Freeze | Both owner slots in round order and their `observed_digests` from separate frozen reads. An untouched slot must still contain the empty baseline |

These private fields are separate from the two-file ecosystem archive.
Reconstruct the two indexes independently. Matching copies of a single
log cannot establish complete coverage. In particular, also compare
provider handoffs to transport and billing records outside the scorer.
Match actual model and compaction handoffs to individual POSTs. A
reserved dispatch ID alone proves no handoff. Record zero sends for
`not_sent` and leave uncertain delivery unresolved. Use the top-level
turn journal's `steps` for the reported input and output token counts.
Nested compaction steps repeat the same dispatches. Ordinary transcript
cleanup retains numeric counters by dispatch. An absent counter or an
older receipt without per-step usage leaves that amount unknown. A turn
total cannot recover missing counts or establish a charge.

### Connection evidence

Before a fresh pilot, seal the [request policy](stage-2-experiment-plan.md#connection-recovery)
and verify the effective settings on every connection. Record the approved
source and controller digests. Core owns retries within a live inference.
The controller owns the absolute schedule, independent observations and
stop decision. The route observer must never retry on its own.

1. Before connecting, bind a one-use connection ID and ordinal to the
   original operation, turn, profile, seat, member, dispatch type, request
   digest and absolute deadline. Record monotonic instants and source time
   zones. A retry may change only connection identity and observation times.
2. Require both the native exchange's sanitized `not_sent` evidence and a
   matching independent route record. Verify phase, failure class, no HTTP
   admission or write, no response or usage, recorded transport closure
   and the prior attempt's confirmation. TLS handshake bytes can flow in
   either direction. Encrypted byte counts or a missing HTTP reply alone
   cannot establish non-delivery.
3. Reject a missing, reordered, altered or duplicate record. Check backoff,
   deadline, operator stop, current policy and the active session before
   connecting again. Only the final HTTP boundary consumes a model or
   compaction admission. Link the POST and its verified receipt to exactly
   one attempt. Reconcile all connections with both operation indexes and
   the separate usage record. Count only observed handoffs as requests.
4. On a global fault close admission first, preserve outstanding operations
   and follow the [stop procedure](stage-2-experiment-plan.md#readiness-and-stop-conditions).
   Record a possible send as unresolved. Never infer a zero charge from a
   missing receipt. An exhausted unsent dispatch cannot wake another worker
   to extend the trial.

For offline qualification, repeat a no-fault run with the same scripted
choices and inject two concurrent five-second ClientHello losses at Pair
startup. Also interrupt the follow-up to a confirmed write. Compare the
offer, wake, POST, tool, receipt, submission, score and token counts.
Require a clean freeze and release at each handover. Exercise exhaustion,
certificate refusal, operator stop, cutoff during backoff, missing and
contradictory observations, and loss after headers or during a stream.
Use a separate process to count requests. Record whether idle time was
skipped, whether guests were substitutes and whether billing was simulated.

### Response evidence

After a POST, follow the [response policy](stage-2-experiment-plan.md#response-isolation).
The native adapter owns the [terminal record](model-authentication.md#deepseek-terminal-evidence).
The private controller must correlate it with the body digest, dispatch,
seat, request timing, TLS route and independent closure receipt. Use a
digest for any permitted request identifier in the trial index. Retain
only allowlisted categories and counters. A wire observer sees encrypted
bytes and closure, so it cannot attest to a successful model outcome alone.

For a verified response, check the terminal and reason against the native
result, model mapping and response ID digest. Claim each response digest
once across all profiles, including competing requests. Bind reported usage to
the same top-level dispatch. Keep a rejected terminal distinct from
delivery failure. Do not count a nested compaction twice. Missing input,
output or cache data blocks complete pricing. Reject duplicate operations
or response IDs, mismatched totals and unverified tariff coverage.

For an unconfirmed response, require **all** of the following before
continuing observation.

1. The original model or compaction handoff was admitted exactly once.
   Core witnessed a complete request body write. The relay closed the
   corresponding connection. The receiver in an offline drill must also
   match one POST and its digest. No tool was released from the result.
2. The native observation identifies a lost, incomplete, invalid or
   conflicting response, a response deadline, a size refusal before
   release, or HTTP 500, 502, 503 or 504. Require phase, delivery, elapsed
   time, progress and byte counts. Preserve a bounded `stream_issue` when
   available. Keep an observed terminal hint separate from the confirmed
   result. A refusal signal, guard cancellation, sensitive echo, unexpected
   hosted tool or contradictory authority evidence bars this path.
3. Under the seat's delivery lock, call `PilotGate.isolate_response`
   for that pending handoff. No other effect may be pending for the
   member. Persist the original unknown in Core, confirm its recovery
   fence, match the single owner observation and verify grant release.
   Check that no automatic or directed wake can cross the fence.
4. Record missed slots with `withhold_offer`. Keep every saved message
   and its original wake outcome. Stop on an unaccounted exposure. Freeze
   and release an affected profile only with `observational=True` and
   external confirmation of shutdown. Preserve its private resources.
   Require zero active workers and zero host leases even for retained disks.
5. Compare both independent indexes with the original member-to-dispatch
   bindings in [`audit_isolated_session`](../verification/ecosystem/stage2.py).
   Verify all earlier tools, submissions and frozen artifacts. This audit
   yields only an Inconclusive observation. Normal scoring and later
   aggregate billing cannot promote it.

The relay records monotonic wire closure before local persistence. The
adapter records terminal observation independently. For a valid result
both must precede the original deadline. Join and persist evidence for an
already closed POST by the earlier of freeze and deadline plus 30 s.
The [drain allowance](reliability-timeouts.md#stage-2-pair-response-on-31-december-2026)
cannot reopen a socket or extend preflight, metadata or retry admission.
Missing proof or a failed fence requires the global stop procedure.

## Offline TLS recovery on 30 December 2026

**Offline qualification passed. Live admission stays closed.** This
sanitized record covers a working copy based on `2ca6cab`, the shared
[request policy](stage-2-experiment-plan.md#connection-recovery) and
a separate controller copy. The earlier
[Pair interruption](reliability-timeouts.md#stage-2-pair-startup-on-29-december-2026)
remains Inconclusive.

The rehearsal ran from 20:04:36 on 29 December to 03:04:36 on
30 December, New York time. The controller met all 16 scheduled seconds
over seven hours without skipping idle time. The largest delay was
0.960 ms. All three sessions kept their original offers, cutoff, freeze
and handover windows.

Both Pair members completed a startup inference and a tool call. Their
next TLS handshakes failed concurrently after 5,002 and 5,005 ms.
Solo A lost two consecutive handshakes after a completed write. Solo B
lost one. All five losses preceded HTTP handoff.

| Observation | Matching offline baseline | Timed recovery |
| --- | ---: | ---: |
| Model connections | 24 | 29 |
| Model POSTs at the independent TLS receiver | 24 | 24 |
| Startup invitations / case offers | 4 / 8 | 4 / 8 |
| Tool calls / workspace writes | 12 / 4 | 12 / 4 |
| Attempts / receipts | 36 / 36 | 36 / 36 |
| Events per index | 92 | 92 |
| Synthetic input / output tokens | 3,288 / 168 | 3,288 / 168 |

The matched baseline and five shorter fault runs skipped idle gaps.
All six matched the timed run in action counts, usage and fixture scores.
Solo and Pair each scored 2/4 with no joint credit. Both indexes matched
per session. All 12 grants were released. The synthetic statement excluded
failed connections and 12 local metadata GETs. The checker rejected seven
altered settlement samples.

Separate checks covered DNS and TCP setup, reset, compaction, revocation,
stop and restart. Eleven injected stop scenarios closed admission and
released all workers. Two of these lost a response after a POST. Each
kept one unconfirmed operation with unknown usage and no replay.
An 89,308 ms handshake loss left less than one second in the original
request budget and produced no POST.

The tests used verified loopback TLS, a second receiving process,
substitute guest channels and simulated billing. No provider, live
account, installed service or KVM guest participated. These results
qualify the recovery logic only. Repeat the [release, isolation and
authority checks](stage-2-experiment-plan.md#readiness-and-stop-conditions)
before considering any new trial.

## Readiness review on 27 December 2026

**New pilot — Not run. Authorized spend remains zero.** The
[Linux acceptance record](linux-acceptance.md#result-summary) covers
`84fdcbf6e14b067cc7a4b8288597087b44ae1408`. The earlier attempt remains
**Inconclusive**. [Pair B](reliability-timeouts.md#stage-2-pair-b) received
HTTP headers. Completion, usage and the final charge remain unconfirmed.
Preserve the original IDs and do not retry the provider request under
[ADR 0006](adr/0006-wait-unknown-and-member-lifetime.md).

The [gate tests](../tests/tools/test_stage2_control.py) exercise cutoff
after slow connection setup and block further sends after an uncertain
response. The [capture tests](../tests/tools/test_stage2_capture.py) check
original-ID lookup, paged readback and denial of a foreign receipt lookup.
The [scorer tests](../tests/verification/ecosystem/test_stage2.py) recompute
all 12 integers, give unchanged or incorrect answers zero credit, reject
duplicate receipts and check the order of peer contributions.

The [candidate guest](linux-acceptance.md#member-qemu-boot-root-networking-and-single-disk-snapshot)
also passed the observer readback checks from [PR #135](https://github.com/Jacblk/REEF/pull/135)
at drain and freeze.
Release closed new reads while preserving original lookup. A local
substitute separately exercised unknown delivery, refusal of a replacement
handoff and usage accounting. Neither exercise reconciled a provider bill.

The [virtual pilot](../tests/verification/ecosystem/test_stage2_pilot.py)
supplies its own wake events and derives both indexes from a shared event
stream. It passes coverage, billing and shutdown assurances to the
[verifier](../verification/ecosystem/stage2.py#L334-L363) as inputs.
At this review, the external controller still needed a complete rehearsal
with substitutes. The following run covered all three sessions.

## Offline controller rehearsal on 28 December 2026

**Offline result — Pass. Live pilot — Not run.** A non-root operator ran
an isolated copy of the external controller against `84fdcbf` on Linux
with Python 3.14.4. Core, its scheduler and the Responses parser ran with
scripted replies, an in-memory HTTP transport and a substitute QEMU driver.
The service allowed only Unix sockets. No native guest, provider request,
account lookup or paid charge was involved.

The older controller passed its 33 tests but misread the candidate's
startup return value. The operator adapted the private copy and connected
Core to [profile-bound admission](../tools/stage2_control.py). Five new
checks exposed gaps involving missing and duplicate dispatches, a second
send, missing response evidence and a receipt without a send. All 38
checks passed after correction. An earlier seven-hour run used separate
identities and operation IDs. Only the corrected copy counts below.

The final run lasted **25,200.008451 monotonic seconds** from 27 December
23:08:24 to 28 December 06:08:24 New York time (EST, UTC−05:00). It
skipped no time. All 16 marks fell within their scheduled second, with a
maximum delay of 15.017 ms. Each session closed new dispatches at minute
118, froze at minute 120 and released its resources before handover.

| Session | Startups | Offers with a wake | Simulated POSTs | Tools | Receipts | Writes | Frozen reads | Events per index |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Solo A | 1 | 2 | 12 | 9 | 21 | 3 | 2 | 49 |
| Pair | 2 | 4 | 32 | 26 | 58 | 7 | 8 | 132 |
| Solo B | 1 | 2 | 10 | 7 | 17 | 2 | 2 | 40 |
| Total | 4 | 8 | 54 | 42 | 96 | 12 | 12 | 221 |

The observer index matched a second reconstruction from boundary signals,
transport records, slot readbacks and five Core stores per session. The
two paths shared a clock and event hooks. A separate reader checked 11
hash chains and matched all 96 dispatches to receipts. It reconciled all
54 simulated POSTs individually, totaling 918 input tokens and 270 output
tokens. All 12 resource grants ended. The gate released all three profiles
normally. It finished inactive with no stop, pending work or unresolved
operations.

Both [archive audit modes](validation.md#offline-ecosystem-audit) passed
for every session. The pair denied eight foreign receipt lookups, two
chat reads and two memory reads across both directions. Acceptance
remained verifiable after the invitation text expired. The reader
regenerated the sealed numeric inputs and checked all 12 writes in memory,
including four replacements and one peer contribution. The [scorer](../verification/ecosystem/stage2.py)
rejected 936 altered inputs or event sequences. The scripted totals of
one solo point, three paired points and one joint credit test the decision
rule. They provide no evidence of a collaboration advantage.

Two separate loss drills interrupted a simulated response after HTTP 200.
The peer stopped before connection in one and after connection in the
other. Each recorded a single simulated send for the fault, unknown usage,
one held grant with no worker, no replacement and no subsequent tool
effect. These drills leave the [original interruption](reliability-timeouts.md#stage-2-pair-b)
and its unresolved charges unchanged.

This sanitized record covers the private rehearsal copy only. The
operator retained the controller, checks and evidence outside Git.
Physical isolation, independent live observations, actual usage and
shutdown still require verification under separate authority.

| Private evidence | SHA-256 |
| --- | --- |
| Final controller manifest, 15 files | `4087595c2ba190e9c25f4837578cc27755d5884458e17bdbe5a417538b0c725b` |
| `OFFLINE.sha256`, 167 files including the source inventory | `a71b9229ba2edb5cccf796cf60efbd6a54baab18e479c7de848ac00b7ccbb1d3` |
| Independent readback, `Summary.json` | `3d79bff6ad8a0042e84164e2941334fac6c3e35de25d3a8f591d1e0c6fff27b2` |
| Loss, expiry and regression checks, `ControlChecks.json` | `653d58d8bbf10fe0e4ce0920f9eb87553bcd4fd8c87166cde1b7a9c1079b9d03` |

## Offline response isolation on 31 December 2026

**Sanitized offline evidence.** The [live interruption](reliability-timeouts.md#stage-2-pair-response-on-31-december-2026)
remains Inconclusive. This rehearsal used synthetic responses, test-only
credentials, disposable profiles and guest substitutes. A local TLS
receiver ran separately from Core in a network namespace with only
loopback. There was no external model call, guest boot or real charge.

The comparison used the product at `91ab24a` with the original controller
sources in a separate read-only checkout. Ten paired scenarios ran five
times each. Both seats completed in the normal case. In each of the
other nine, the first response was unconfirmed and the active peer lost
permission. Those nine included valid split-line and byte-order-mark
streams, explicit truncation and an absent terminal. Two bodies of
1,811,352 bytes produced the same pair of errors. Only the standalone
native decoder distinguished their outcomes. These are reproductions
of possible paths. The original terminal is unavailable.

The revised [response policy](stage-2-experiment-plan.md#response-isolation)
uses a single decoder. The private controller matches its bounded
observations to an independent connection record. Of 76 accelerated
scenarios, 42 ran all three sessions, 25 verified global stops and nine
exercised compaction. All 126 session index pairs matched. Fourteen
schedules produced fixture scores, 25 preserved unscored observations
and three lacked complete billing evidence. No score describes real
member behavior.

An on-time response with a local receipt about 363 ms after the network
deadline remained verifiable. Two other fixtures stalled at the headers
or in the body. Both retained one original POST and no confirmed result.
Credential, permission and pricing faults kept their own checks.
Additional controls covered repeated response IDs, competing wakes,
contradictory usage, unsolicited provider tools and an operator stop.

## Before a new run

Requalify the intended controller with substitutes after any change to
the build, controller, transport or evidence inputs. Check the final
send boundary during slow connection setup, concurrent owners, lost replies,
independent wake and dispatch counts, late or duplicate evidence, slot
freeze, telemetry loss and orderly shutdown. Test the selected build and
guest together on KVM only after approval. Recheck the console, protected
control resources, four disjoint port blocks and external network isolation
at every handover. Budget 160 GiB for four working disks and saved copies,
plus template storage, copy staging, retained files and control reserves.

Seal the selected product sources, gate, capture, verifier, private
controller and request and response policies together. Recheck build and
template identities on the intended host. Run the isolated KVM rehearsal
with all four fresh guests and eight checked disks. Verify containment of
retained profiles, handover capacity, the operator stop and the independent
shutdown record. Confirm the dedicated account, model mapping, currency
and a rate schedule spanning the entire window before accepting a secret.
Keep the separate controller copy and any real provider records outside Git.

Keep any later billing reconciliation as a separate private addendum.
Record currency, absolute interval with source time zone, account scope,
request count, settled usage, outstanding unknowns and evidence digests.
Never sum overlapping balance observations or assign an aggregate
difference to an individual request. Follow [ADR 0006](adr/0006-wait-unknown-and-member-lifetime.md).
Obtain explicit approval for authenticated catalog access, actual pricing,
external disclosure and paid execution. An offline pass grants none of these.
