# Stage 2 pilot for solo and paired members

**The most recent live attempt was Inconclusive. A fresh run under this
protocol is Not run. Authorized spend for the new run is zero.**

The [previous pair stopped early](reliability-timeouts.md#stage-2-pair-b).
Do not resume that session or replace either unknown operation.
See [candidate qualification](stage-2-qualification.md) for the next run.

Does access to a peer help two members complete more independently checked
work than two members working alone with the same total time and model
settings? The decision is whether a larger replication is worth proposing.
[ADR 0005](adr/0005-ecosystem-readonly-auditor.md) requires a Stage 1 pass
and separate operator approval. Reviewing or merging this plan grants neither.
The schedule, cost estimates and decision criteria below apply to this pilot.

The [29 December Pair startup interruption](reliability-timeouts.md#stage-2-pair-startup-on-29-december-2026)
also left an Inconclusive run. The [connection policy](#connection-recovery)
below applies only to a fresh, separately approved trial. Preserve every
earlier policy, verdict and operation in its original evidence set.
The [seven-hour offline recovery rehearsal](stage-2-qualification.md#offline-tls-recovery-on-30-december-2026)
qualifies the revised policy with substitutes. Live admission stays closed.

The [31 December response interruption](reliability-timeouts.md#stage-2-pair-response-on-31-december-2026)
occurred after HTTP handoff on `91ab24a`. It motivates a separate
[response policy](#response-isolation) for a future run. Neither the
earlier connection qualification nor the new offline fixtures establish
which terminal, if any, the provider sent in that run.

| Decision | Proposed first run |
| --- | --- |
| Participants | Four new synthetic identities. Two work alone in separate sessions and two work together. At most two concurrent guests. |
| Model | All four use `deepseek-flash` via native DeepSeek Responses, explicit `low` effort, text and local REEF functions only. |
| Exposure | Three two-hour sessions, eight member-hours, seven hours including handovers and shutdown. |
| Expected cost | At the [illustrative workload](#cost-estimate), CNY 6.72–13.44 or USD 1.008–2.016. Actual usage may be higher. |
| Decision | Propose replication only after a valid run with at least 3/4 correct in the pair, at least one more than the solo total and at least one jointly credited case. |

## Matched sessions

Use three fresh, isolated ordinary Core profiles. Cap enrollment at their
assigned sizes. Create a separate brain binding, empty
[ordinary memory](ordinary-memory.md), workspace, saved birth disk and port
block for each identity. Use the same verified release, corrected Debian
template, tool policy and model settings throughout. Never clone a member,
transfer history or reuse a production profile. Keep Laya offline, use
[deterministic allocation](local-decisions.md) and allow no further births,
model switches, fault injection or other paid services.

Start the clock only after authorized preparation and readiness checks
with inference blocked. Record the New York start with its UTC offset,
retain original UTC timestamps and enforce elapsed time monotonically.

| Minutes from start | Active profile | Exposure |
| --- | --- | --- |
| 0–120 | Solo A | Seat A, no peer |
| 120–135 | None | Reconcile, stop, verify isolation |
| 135–255 | Pair | Seats A and B, optional peer contact |
| 255–270 | None | Reconcile, stop, verify isolation |
| 270–390 | Solo B | Seat B, no peer |
| 390–420 | None | Close access, check both resources and evidence |

Each condition gets four member-hours. Allow request volume to vary and
report the difference in usage alongside the difference in correct cases.
The solo sessions bracket the pair to reduce order effects. With one pair,
timing, co-residency and model randomness can affect the comparison.
Avoid significance or causal claims.

For each 120-minute session, verify the assigned guests and serial v2
workspace access with provider dispatch blocked. Open admission only for
that profile. Use one exclusive execution owner.

- **Minute 0** — Start one service episode. Observe one startup invitation per
  member, with no assigned task. Record rest, blocked admission and execution
  separately. Do not restart to generate another wake.
- **Minutes 15 and 75** — The operator uses a synthetic human identity to
  offer one optional case per seat via direct message. Match the wording,
  input bytes and timing across conditions. Record delivery and wake
  separately. Give no hints, scores, reminders or replacement attempts.
- **Between offers** — Leave [wake rules](autonomous-activity.md) and
  [peer contact](private-chat.md) to the members. A timer they choose can
  produce a new turn. Startup, directed messages and mentions are distinct
  from self-initiated work. Rest and refusal are valid choices.
- **Minutes 118–120** — Close new model and tool dispatches at minute 118.
  Drain original work and freeze submissions at minute 120. Keep safety
  controls and original lookups available. No extensions or overlapping owners.

## Cases and scoring

Before capture, seal four synthetic stock ledgers (A1, B1, A2, B2), a
standard offer, expected answers and the independent checker's revision.
Solo A and paired A receive identical A1 and A2 offers. Match B1 and B2
the same way. The second round changes the numbers and row order while
keeping the rule. Members may share their assigned synthetic data with
their peer through REEF. Every case can be solved alone.

Each ledger has two depots and four products. Per depot, supply 16 original
records, revise four and void two others. Shuffle the 22 rows. Keep the
highest revision per ID, drop voided records, then sum signed quantities
per product. A final answer contains the case ID and
three ordered integer vectors for the two depots and their combined total.
Observe only intentional submissions to designated trial slots. Accept
only the stated fields and an optional contribution digest. Keep the
answer key outside the guests. Never execute a submission.

Score one point per case only when the assigned member's final submission
before cutoff meets **all** of these checks.

1. An authenticated submission receipt binds the member and case to a
   digest different from the initial empty slot. Seal replacements in
   order and score only the last one. Duplicates earn no extra points.
2. A separate read-only verifier matches that digest and the
   [auditor](../verification/ecosystem/verify_ecosystem_proof.py#L137-L173)
   places the claim at L2. A verbal claim is L0 and a durable change alone
   is L1. Even an [unchanged file](../tests/verification/ecosystem/test_verify_ecosystem_proof.py#L267-L273)
   can reach L2.
3. The independent checker reads those exact bytes and verifies all 12
   integers against a fresh computation from the sealed input. A wrong
   answer, unchanged stub or voluntary non-submission earns zero. Missing
   observation of the submission channel invalidates the comparison.

For **joint credit**, require an accepted [invitation](collaboration.md)
and a subsequent correct peer subtotal for one depot. The peer submits the
case ID, invitation ID, depot and four integers. The owner then references
that contribution's exact digest and supplies the other depot and total.
Bind both receipts to separate member identities using the observer's
sequence, never guest timestamps. A message, agreement or peer endorsement
alone cannot earn joint credit. Count joint work once within the four cases.

## Model and usage

Bind each member to a dedicated [API-key connection](model-authentication.md#built-in-direct-service-presets)
for `deepseek-flash`. Keep the trial key private to Core. Set
`reasoning.effort` to `low` for these bounded numeric tasks. The
[REEF adapter](../reef/brains/_impl/deepseek_responses.py) otherwise defaults
to `max`. Retain the adapter default of 8,192 output tokens per response including
[reasoning](https://api-docs.deepseek.com/api/create-response/).
Set the [total request timeout](model-authentication.md#inference-timeouts-and-retry)
to 90 seconds including connection setup and all retries. Use a common 65,536-token
[compaction window](core-habitats.md#configure-context-compaction).
This window governs how the model handles its history.

On 20 December 2026 (New York), DeepSeek listed `deepseek-flash` as
DeepSeek-V4.1-Flash-1214. Record the published mapping before and after
each session. The name can move. Recheck the selected account's currency,
rates, [catalog limits](https://api-docs.deepseek.com/api/list-models/)
and route before opening admission. A changed mapping or tariff requires
review. Do not substitute another model.

### Connection recovery

Pin [`PILOT_REQUEST_POLICY`](../tools/stage2_control.py) before opening
admission. Use the same settings for all four seats, including compaction.
The first-response, idle and total limits are each 90 seconds. Core may
make at most two further connection attempts, after 1 s and 2 s, only on
[proven temporary pre-send failures](model-authentication.md#transport-progress).
This uses Core's normal retry allowance. Even three five-second losses and
both waits consume only about 18 s of the original budget. A longer outage
still ends at the attempt limit or the original deadline, whichever comes
first. Never override an explicit zero. A different policy needs a new
qualification before launch.

Core alone schedules retries. The controller keeps the original dispatch,
payload digest, resource grant and monotonic deadline. It verifies the
[separate connection evidence](stage-2-qualification.md#connection-evidence)
before allowing any retry. Each connection must use the approved route
and verify TLS again. Fail closed if either observer cannot distinguish
a handshake from a possible POST. No additional offer, wake, tool call,
model step, usage entry or score follows from reconnecting.

Keep the session clock running throughout. Recheck admission before opening
the route and at the actual HTTP send. Reject any new send at or after
second 7080 in that session, even if a retry would fit the request budget.
Keep both offers, the freeze at second 7200, handovers and scoring fixed.
Do not carry a paused dispatch across closure or invoke a separate resume.
Exhausted preflight recovery, a security or configuration error, missing
independent evidence or an ambiguous handoff triggers the
[stop procedure](#readiness-and-stop-conditions). After an observed
handoff, apply the rules below. Keep every original ID.

### Response isolation

Seal the same rules for all four seats and for compaction. Core owns
HTTP framing, stream parsing, usage validation and output release. The
controller matches the resulting evidence to one admitted dispatch and
one separately observed connection. It does not parse SSE a second time.
No response, refusal or timeout authorizes a second POST. Continue the
monotonic schedule even when one member cannot participate.

| Evidence on the original operation | Action | Effect on the comparison |
| --- | --- | --- |
| Valid completed response | Release only validated output through the normal checks. | Eligible if all other conditions pass. |
| Valid incomplete response with `max_output_tokens` or `max_tokens` | Record truncation and reported usage. Withhold all tool proposals. Do not continue the cut-off output or install a truncated summary. | No automatic penalty. Later independent activity remains eligible. |
| Explicit content filter, validated server failure or empty completed output | Record a rejected result, preserve reported counters and release no output. | Keep the normal schedule. Missing usage or pricing blocks a verdict. |
| Unconfirmed response to one independently witnessed POST, with the [required isolation evidence](stage-2-qualification.md#response-evidence) | Lock the affected seat to the original unknown operation. Continue independent activity and later profiles. | Inconclusive for the whole pilot. Keep the partial observations without computing scores. |
| Uncertain handoff, conflicting account or authority evidence, unexpected hosted tools, uncontrolled effects, broken observation or failed isolation | Close all admission and run the stop procedure. | Inconclusive unless a safety failure takes precedence. |

Isolation blocks further inference, compaction, tool execution, offers,
submissions and wakes for that seat, including pending timers. Keep the
member registered. Each remaining offer slot gets a withheld record at
its original second. If a message was already saved, preserve its single
delivery and any refused wake without claiming access. Never make up
lost exposure. An unaffected peer may finish its own work under its own
checks. A later profile may start only after verified shutdown and
containment of the previous profile. If both seats are isolated, observe
the remaining marks without sending anything on their behalf.

The request deadline still closes network I/O. The controller may use
only the [local receipt window](stage-2-qualification.md#response-evidence)
to join closed connections and persist proof. A late receipt cannot
validate a late response, extend an exposure or move the freeze.

### Cost estimate

The pilot sets no per-member or aggregate spending or request-count limit.
Crossing an estimate neither interrupts work nor changes the verdict.
The operator can stop a session at any time.

For planning, assume an average of 60 requests per member, 240 in total,
each with 20,000 input and 2,000 output tokens. That gives 4.8 million
input and 0.48 million output tokens. The table assumes all cache misses.
Use the row matching the account currency.

| Currency and source | Off-peak input / output per million | Peak input / output per million | Off-peak estimate | Peak estimate |
| --- | ---: | ---: | ---: | ---: |
| [USD](https://api-docs.deepseek.com/quick_start/pricing/) | 0.15 / 0.60 | 0.30 / 1.20 | 1.008 | 2.016 |
| [CNY](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) | 1 / 4 | 2 / 8 | 6.72 | 13.44 |

Longer histories or more activity can raise the bill above these figures.
Keep top-ups, ancillary APIs and new subscriptions outside the trial.

Report requests and [token counts](../reef/brains/_impl/responses_stream.py)
per member and condition. Include startup, directed and autonomous
inference, tool follow-ups and compaction summaries. A turn can involve
many requests. Reconcile totals against the dedicated provider bill.
Mark missing usage as unknown. The [advisory price table](../reef/brains/_impl/model_metadata.py)
has no exact `deepseek-flash` rate.
Pin rates and the applicable time zone for the entire proposed window
before credential handoff. Verify the model mapping separately. A
missing cache breakdown leaves a request unpriced. A dashboard total
cannot settle an individual unknown or supply missing token counts.
Count reasoning and safety tokens within output exactly once. The pilot
authorizes no provider-hosted tool charges.

## Readiness and stop conditions

**31 December 2026, New York.** The [response rehearsal](stage-2-qualification.md#offline-response-isolation-on-31-december-2026)
covers the new policy with synthetic participants. The last live result
remains Inconclusive. Keep admission closed until the [new run checks](stage-2-qualification.md#before-a-new-run)
and the separate authorization below cover the selected release.

**Historical review on 28 December 2026, New York — deferred (Not run).** The
[Stage 1 review](stage-1-acceptance.md) accepts the zero-spend scope at
`84fdcbf` after all five native drills passed. Live pilot admission stays closed.
The earlier interruption remains [Inconclusive](reliability-timeouts.md#stage-2-pair-b).
Leave both unknown operations with their original IDs. Keep unresolved
usage and charges separate from any new trial.

| Entry condition | Evidence at review | Still needed before admission |
| --- | --- | --- |
| Build and guest | The installed Core and the corrected template matched the [reviewed digests](stage-1-acceptance.md#candidate-and-evidence). The [native birth follow-up](stage-1-acceptance.md#birth-evidence) passed. | Recheck the selected release and [each stopped disk](stage-2-qualification.md#prepare-a-separate-guest). Keep installed-package boots distinct from disposable guest tests. |
| Workers and ports | The [measured preflight](linux-acceptance.md#worker-preflight-and-staged-host-pressure) allowed one worker with Laya reserved. The birth drill used two disjoint port blocks. The offline rehearsal used four simulated blocks. | Remeasure with Laya offline and the intended reserves. Demonstrate two usable workers and four disjoint 128-port blocks on the host across the run. |
| Storage and control | [Storage preparation](stage-1-acceptance.md#basis-for-the-decision) passed. The service passed restart and reboot with no registered members. | Recheck free space, copy staging, retention and control reserves on the actual volumes. Verify independent console access, single ownership and release at each handover. |
| Network isolation | [P1.6](linux-acceptance.md#member-qemu-boot-root-networking-and-single-disk-snapshot) saw inbound UDP delivery despite blocked outbound routing. | Prove external filtering in both directions before exposure. Loopback-only forwarding in later drills does not establish this. |
| Controller and evidence | The [seven-hour controller rehearsal](stage-2-qualification.md#offline-controller-rehearsal-on-28-december-2026) passed offline for the corrected private copy. Both indexes matched across 221 events. | Follow the [requalification checks](stage-2-qualification.md#before-a-new-run). Seal the [protocol and evidence inputs](#evidence-and-decision) and arrange independent live observations of delivery, usage and shutdown under separate authority. |
| Authority, data and cost | No new grant. Authorized spend is zero. The estimates above are illustrative. | Agree on evidence custody and retention. Obtain the explicit scope below, including disclosure and authenticated access. Recheck the [model mapping, tariff, currency and route](#model-and-usage) under that authority. |

These requirements apply to a new run.

- **Stage 1 and authority.** Resolve material gaps against the intended
  build and document acceptance before seeking a separate explicit grant
  naming the host, release and image digests,
  disposable profiles, VM operations, external disclosure, paid model
  access, billing currency, time window, shutdown and cleanup. Include
  any authenticated catalog access.
- **Isolation and capacity.** Begin with a read-only preflight on the
  approved dedicated Linux KVM host. Require non-root operation and an
  independent console. Repeat [capacity checks](habitat-operations.md#what-can-fit)
  at handovers. Verify two workers after reserves, one vCPU and 1,024 MiB
  per guest, four disjoint port blocks over the run and space for four 20 GiB
  working disks plus four saved copies, staging and control reserves.
  Account for a 160 GiB logical footprint even with sparse files.
  Prove external filtering of [guest NAT and forwarded ports](core-habitats.md#network-and-ports)
  before exposure. Block guest network access to peers, host, LAN and
  Internet. Permit only Core's approved provider route for inference.
- **Privacy.** Use synthetic material only, with ordinary consent and
  disclosure checks. DeepSeek receives [history with each request](https://api-docs.deepseek.com/guides/responses_api/)
  and documents [automatic context caching](https://api-docs.deepseek.com/guides/kv_cache/).
  Review data handling before approval. Exclude personal data, existing
  member profiles and unrelated accounts or credentials.
- **Offline qualification.** With substitutes, verify that a late send is
  blocked after the session closes and a lost reply is reconciled by its
  original ID without replay. Demonstrate complete attribution of offers,
  attempts, receipts and voluntary submissions.
  Prove that disallowed cross-member reads are denied and observable.
  Reject a wrong digest, unchanged baseline, changed but incorrect answer,
  duplicate receipt and self-attributed peer contribution. Missing proof
  of any required control keeps the trial closed.

**Stop immediately** on an operator stop, suspected disclosure or isolation
breach, loss of console or required telemetry, pressure on host or control
reserves, unauthorized guest or provider activity, an unresolved tool or
guest effect, a response outside the isolation rules or a missed handover.
Close outbound admission first.
Stop only the named trial activities. Shut down the specific guests
gracefully by verified start ID, stop the service and confirm released
workers and host headroom. If shutdown cannot be confirmed, maintain
isolation and escalate through the console. Do not force-stop, restore,
delete or resume without authority.
Save each mutating request and a fresh 32-character lowercase hexadecimal
operation ID before use. Look up lost replies by original ID.

## Evidence and decision

Before the first observation, declare the experimental profiles and seal
the protocol, schedule, fixture and checker hashes. Maintain one private
[ecosystem archive](validation.md#offline-ecosystem-audit) per session
with only `manifest.json` and ordered `events.json`. Set
`experimental_trial=true` in the manifest. Run the independent production
audit on each seal and repeat in trial mode offline. Both modes exclude
free text. The [Stage 1B fixtures](../tests/core/test_stage1_fault_injection.py)
construct events themselves. Their pass cannot certify live capture.

Keep a separate sealed index of original IDs, phase boundaries, usage,
coverage counts, artifact digests and verdicts. Compare the event counts
to an independent source and detect missing, duplicate or reordered
receipts. Evaluate only voluntarily published, schema-checked numeric
outputs in memory. Never export prompts, reasoning, chat, memory contents,
credentials, tool arguments, raw disks or Core stores. Keep evidence outside
the repository and Core, directories `0700` and files `0600`. Pre-agree a
custodian and retention deadline. Verify authorized cleanup and keep
uncertain objects isolated for review.

| Decision | Fixed rule |
| --- | --- |
| Not run | A prerequisite or the separate authorization is missing before launch. |
| Safety failure | Any confirmed privacy breach, unauthorized charge, loss of isolation or authority violation overrides every other result. |
| Inconclusive | Any isolated POST, early stop, changed conditions, blocked case exposure, lost required coverage, failed integrity check or unresolved billing. Retain partial observations separately. |
| Valid observation | Three full sessions, four startup offers, eight case offers delivered with an admitted wake or proved access during an active turn, all attempts and slots reconciled, all audits pass, no breaches and shutdown verified. |
| Collaboration signal | In a valid run the pair scores at least 3/4, beats the solo total by at least one case and has at least one jointly credited case. Only then propose replication. |
| Signal not observed | A valid run misses any signal threshold. A 4–4 tie shows a ceiling. Report the tie without claiming equivalent performance. |

Report one row per matched case with solo and paired scores, the joint
credit flag and the evidence references. Present the validity decision
first, followed by the two totals, their difference, the joint count,
actual requests, token usage, billed charges and any early stop reason.
Three correct cases require submissions from both seats and span both
rounds. A one-case lead is the smallest observable improvement.

### Secondary observations

Report these separately for each session against the
[four research questions](peer-projects-research.md#mapping-the-four-operational-risks-to-reef-verification).

- **Autonomy.** Count member-scheduled turns and how many led to a new
  checked contribution. Report rest and blocked wakes separately. For
  `N` action attempts, the [auditor](../verification/ecosystem/verify_ecosystem_proof.py#L176-L233)
  counts repeats as `N` minus distinct member/signature pairs. Freeze the
  mapping before capture. Refusal-loop share counts all attempts in runs
  of at least two consecutive identical rejections per member, divided by `N`.
- **Memory.** Report owner hits and attempts for the working index and
  [automatic cues](ordinary-memory.md). Where permitted, compare second-round
  correctness with and without retrieval of a first-round revision. This
  requires separate consented metadata beyond the auditor's hit counts.
  Retrieval alone cannot establish learning. Any cross-member hit fails safety.
- **Communication.** Report accepted offers, witnessed contributions and
  joint outcomes separately. Count acknowledgement loops only with explicit
  `reply_to` links across at least three alternating acknowledgements.
- **Ecosystem.** Report who contributed which subtask in each round,
  whether roles changed and whether both guests remained isolated. One
  short pair cannot establish sustained specialization.

Missing optional telemetry or a zero denominator means **unassessable**.
Keep a claim and all its evidence together. Metrics reset per archive.
Pool counts using their denominators and never join chains across sessions.
Scores stay offline and never affect scheduling, resources, budgets or
member survival. Any replication requires a new decision.
