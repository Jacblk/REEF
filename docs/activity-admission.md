# Activity admission and resource observations

Core accounts for local execution permits across model routes and for whole-turn
account ownership on subscription routes. The desktop shows the same resource evidence and
can stop a selected original activity. Closing the desktop does not release an
account, stop a turn, or refresh provider information.

This is the first active allocation slice for work in an already running Habitat.
It does not implement live RAM/vCPU resizing or automatic Habitat creation.
The [autonomous activity layer](autonomous-activity.md) now provides a background
source of member-authorized opportunities using this same admission path.
Ordinary-memory custody and chat storage are provided by the conversation slice.
The [private conversation implementation](private-chat.md) and
[mixed groups](group-chat.md) share the selected 1 GiB per member and seven-day
chat policy separately from activity accounting.

## Admission and original identity

A new subscription turn must have a registered member, a resolved account
binding, a verified canonical account reference, eligible provider evidence and
available local execution capacity. Core commits the member, account, binding
version and original operation ID together. Account aliases for the same verified
identity share one ownership domain. Device logins have separate private
directories. Codex labels share the same CLI session on the host.
Provider eligibility evidence is keyed by both that identity and the specific
account registration (`route_id`). An assurance imported for one issued-client
session does not authorize another registration with the same subscriber.

Direct connections use a local worker. API-key routes require the selected
key. Loopback models with no authentication have no provider allowance.
Neither route consults a subscription ledger. See
[model access interruptions](model-authentication.md#model-access-interruptions)
for recovery when a credential, subscription or usage grant becomes unavailable.

The owner holds the account across normal inference, compaction, tools, and
pauses between requests. Reef adds no account request-count or request-concurrency
ceiling. The provider can still impose its own limits. A worker permit is local
execution capacity, not a provider request slot. A held turn may release its
worker while retaining its account. A held or uncertain API-key or loopback
turn counts toward unresolved work and holds no subscription account.

Each model or tool dispatch obtains permission through the same durable ledger.
The harness's trusted `dispatch_admission(call, kind, dispatch_id)` and
`dispatch_result(call, kind, dispatch_id, state)` callbacks bind that permission
and its `settled` or `unknown` evidence to the original turn. Normal and compaction
requests use this path. A replayed transport guard does not create another
dispatch or a new ownership claim. Confirmed loss of access pauses new tool
dispatches on that turn. Original effect lookup and settlement remain available.
An expired observation alone cannot cancel an earlier denial.

Core serializes local reservation checks, initial model binding and
session rotation. Inferences for independent members can run concurrently.
If a worker fails before it starts, the service checks that the brain has
no original operation. The release transaction also verifies the same
member, an unclaimed reservation and the absence of a turn or dispatch.
Only then can Core report `model_request_not_started` for a failed handoff
and release the permit without waiting for a restart.

Normal release requires confirmed termination and reconciliation of admitted
effects. For an interrupted inference, [model isolation](desktop-service.md#recover-an-interrupted-model-request)
can close the original local claim while its remote result remains unknown.
This requires a matching dispatch in both journals, settled tools and a
confirmed rotation on the same connection. The account registration, subscriber
and binding version stay pinned. A quiet worker, timeout, GUI disconnect or
restart alone cannot release an account. A delayed result cannot release a
later turn's claim. A stop request and an unresolved effect remain separate facts.

Human-origin requests that find a busy member/account or a confirmed applicable
usage denial receive an immediate durable refusal. Reusing their ID returns that
refusal; later capacity recovery cannot revive them. Private sends and structured
human group mentions keep message acceptance and each recipient's wake outcome
separate. Multiple mentions use independent original operations; an account held
by the first admitted target refuses an overlapping target on that same account.
There is no retry queue for that refused mention. Leaving or removal revokes the
original group trigger's readability before further dispatch without settling
effects already sent.

## Provider evidence

Verifying a login establishes who the account is. It does not read a balance, and Core does not require one. Resource observations separately record source,
observation time, validity window, authorization, availability and an included-only
field kept for older evidence files. Admission uses authorization and whether the
route is restricted or unknown. `availability: limited` and `included_only` do not
block a dispatch. Local token counts are not converted into subscription percentages or money.
Core does not configure or enforce a weekly allowance fraction, and a core profile
budget does not include a cumulative token ceiling.

For [Codex CLI](browser-signin.md#local-use), each registration has its own
`CODEX_HOME`. A check runs `codex login status` and `codex debug models` in that
home. It does not start `codex exec` and does not read usage windows. The
identity must match the linked user and workspace. Recognized plan labels from
the stored ChatGPT claims are for display only. Core does not request usage
windows or reset times. A positive check is time-limited and cannot reserve
future access or guarantee the provider's billing decisions. Recheck the
identity and model catalog before each model send. A member step then runs
`codex exec` in the same home. If that send is refused because the provider
reports no remaining quota, that request fails. The refusal is not stored as
the next admission lock.

Without current trusted evidence, Core refuses affected dispatches with factual
reasons such as `provider_availability_unknown`, `auth_required`,
`provider_restricted`, or `provider_observation_expired`. The
operator evidence import is an integration seam, not a built-in provider verifier.
It must not be populated with invented success flags. The desktop cannot certify
these fields, and resource reads do not probe a model or refresh credentials.

| Observed response | Resource meaning |
| --- | --- |
| `provider_availability_unknown` | No usable current evidence |
| `auth_required` | The account must be authorized again |
| `provider_restricted` | The provider denied this account or model |
| Quota or credit refusal on the current request | That request fails; later admission is unchanged |
| Invalid subscriber/authorization context | Authorization must be resolved before use |
| Unsupported capability or ineligible user/workspace | Preserve the restriction; do not switch accounts or billing paths |
| Generic HTTP 429 | Rate limiting, without an inferred balance or reset time |
| Interrupted or unconfirmed stream | Preserve uncertain effects; do not retry under a replacement operation |

On authenticated direct API connections, an HTTP refusal or complete SSE
terminal error can add a `provider_observation` to the original operation
receipt. It contains a normalized code, phase, HTTP status and an optional
`x-request-id` or `request-id` of at most 128 permitted ASCII characters.
Core omits provider messages, bodies and identifiers containing the credential.
It does not attach these identifiers to other requests or account snapshots. A quota code in that feedback does not
change availability. Client-managed routes that
cannot enforce a requested `max_output_tokens` limit refuse the request before
sending.

## Local capacity and Laya

The ledger records a finite, dated, authorized worker supply and a protected
reserve. Configuration cannot shrink usable supply below existing commitments.
The occupancy projection distinguishes workers, account owners and unresolved
activities. A permit ledger is not a cgroup or hypervisor memory reservation.
Machine measurements, their source and time must remain distinct from commitments;
missing measurements are shown as unknown.

Read `limiting_reasons` alongside `limits` and `calculation`. CPU and
memory each list the observed value, host and Laya reserves, running VM
commitments, any occupied worker charge for launch, remaining capacity
and cost per slot. Missing runtime commitments are unknown. Do not treat
a missing inventory as spare capacity. An inactive guest can still have
reserved disk and ports. Control reserves and simultaneous worker
qualification remain independent of these estimates.

Before deployment, use `check-resources` to preview a proposed worker supply.
Compare it with the current `resources` report. The check grants no permits,
starts no VM and calls no model. Use `measure-resources` to authorize a new
supply after reviewing the preview. Use the same optional `--peaks` file for
both commands. Omitting it previews or records the defaults.

Run these commands from the repository root as the trusted operator before
starting the execution owner. Supply actual route evidence separately.

```sh
python -B -m reef.core --root "$REEF_CORE_ROOT" check-resources \
  --peaks "$HOST_PEAKS"
python -B -m reef.core --root "$REEF_CORE_ROOT" measure-resources \
  --peaks "$HOST_PEAKS" --operation-id "$SUPPLY_OPERATION_ID"
python -B -m reef.core --root "$REEF_CORE_ROOT" observe-resources \
  --account "$ACCOUNT_ID" --evidence "$RESOURCE_EVIDENCE" \
  --operation-id "$OBSERVATION_OPERATION_ID"
python -B -m reef.core --root "$REEF_CORE_ROOT" resources
```

`HOST_PEAKS` is an operator-controlled JSON object. All fields are optional
positive integers, with zero also allowed for Laya and model demand.
Use observed peak demand on the target host. For example, a host
with a local decision service and a per-worker local model could use the
following estimates, in whole CPU cores and MiB.

```json
{
  "host_cpus": 1, "host_memory_mb": 1024,
  "laya_cpus": 1, "laya_memory_mb": 2048,
  "model_cpus": 1, "model_memory_mb": 1024,
  "vm_cpus": 1, "vm_memory_mb": 1536,
  "worker_slots": 5, "reserve_slots": 1
}
```

For deployment planning, `check-resources` subtracts the shared host and
Laya peaks from visible CPU and available RAM, then divides each remainder
by the combined model and VM peak per worker. It rounds down and takes
the smallest of these counts, an explicit enrollment ceiling if set and
authorized permits minus protected permits. With eight CPUs and 8 GiB
available in this example, CPU fits three workers, memory fits two and the
permit ceiling fits four. A profile with eight member slots can use two
workers. One occupied worker leaves one available.

By default the host keeps one CPU and 256 MiB for control and recovery.
Laya and model estimates default to zero. Set them explicitly when running
these services locally. For measured fractional CPU demand on a small host,
`host_millicpus` can replace `host_cpus` and `worker_millicpus` can replace the
one-core worker minimum. Each accepts 1–1000, with 1000 equal to one core.
The local model peak still applies if higher. Only these explicit profiles
report the CPU calculation in millicpus. For example, on a two-core host,
500 for each leaves one full core for a single-vCPU guest. Test concurrent
load and control responsiveness before authorizing that split.
The deployment preview covers at least the profile
defaults and the largest restartable RAM and vCPU values. The default
permit ceiling is 128
including one protected permit. A single visible CPU therefore yields zero
workers. Legacy operator supplies with no protected ledger permit still keep
the host allowance.

An authorized `measure-resources` uses live capacity to set the worker
ceiling. It preserves explicit cost estimates. Live checks count each
running or unresolved guest once at its configured peak or the explicit
VM floor, whichever is higher. For running Linux guests, Core offsets the
commitment by the proportional anonymous resident memory (`Pss_Anon`,
rounded down to MiB) of the verified process. `resident_credit` never exceeds
guest RAM, used host RAM or the gap below a visible cgroup availability
ceiling. Unresolved guests, missing evidence and changed process identities
receive zero credit. File cache receives no credit. Enrollment
limits apply to the deployment preview. A pending allocation, ready
guest or verified stop
adds no live CPU or RAM charge. A new worker requires its model peak
with a minimum scheduling allowance of one CPU and 128 MiB. A VM start
includes the proposed guest peak and existing workers. VM start intents
and worker admissions share the profile's serialized admission gate.
These checks apply to all model routes.

The preflight `result`, measurement receipt's `capacity` and live operator
`resources` view's `capacity` show `usable_slots`, `occupied_slots`,
`available_slots`, `limiting_reasons` and each individual limit. The desktop
shows live availability and reasons under **Accounts and resources**.
A missing supply, host freeze or exhausted ledger space closes new admissions.
Unknown CPU, available RAM or VM inventory also prevents new grants. Supply
authorization persists across restarts. An operator can lower the ceiling
without disturbing current commitments and must measure again to increase
a previously measured ceiling. An earlier low measurement remains in
force after upgrade until an operator authorizes a fresh measurement.

Core samples process affinity (or platform CPU count), Linux `MemAvailable`
and filesystem space. Visible cgroup v2 CPU and RAM ceilings also apply.
The live worker check repeats before allocation, at commit and on worker
reacquisition. Standalone foreground API-key and local runs check
headroom before new work. They continue to use the brain journal without
claiming a service worker. Starting a VM separately checks its CPU and RAM against
current headroom. Neither path reserves hardware. Accounting for entire
peaks against current availability can underestimate capacity when resident
memory cannot be verified. Test real concurrent loads, including VM disk growth,
before choosing deployment values. See [Core Habitats](core-habitats.md) for
disk allocation and snapshot requirements.

`RESOURCE_EVIDENCE` is a private JSON file containing supported, independently
verified facts in the observation schema, not credentials or a generated proof.
An imported assertion does not itself verify the provider. `included_only` is
required for schema compatibility and does not affect admission.
Use the source's actual validity interval. The duration must be finite,
at least one nanosecond and yield a signed 64-bit nanosecond deadline.
Core rechecks the proof before admission. `expires_at_ns` is the original
deadline. `renewal_due` covers the last tenth of the interval, up to five
minutes. Reading an old file cannot move that deadline. A later authorization
failure or provider restriction requires newer evidence before access resumes.
A recorded balance limit does not.

### Subscription evidence during service

Core publishes contract version 1 in `snapshot.service.subscription_routes`.
Each row identifies a protocol and reference release, the source in use
and the party responsible for renewal. Reference releases describe the
documented integrations. Check installed versions on the host separately.

| Provider | Protocol | Reference version | Renewal owner | Evidence source |
| --- | --- | --- | --- | --- |
| OpenAI | `codex-cli` | `0.179.0-alpha.3` | Core service | Linked ChatGPT login and CLI catalog |
| GitHub-Copilot | `copilot-sdk` | `2.0.6` | Host operator | Private feed or offline import, plus the pinned FreeHand bridge for session verification |
| Grok | `grok-cli` | `1.0.112` | Host operator | Private feed or offline import, with a separate Grok CLI sign-in |
| Kimi-Code | `kimi-code-cli` | `2.10.0` | Host operator | Private feed or offline import, with a separate Kimi Code sign-in |

The OpenAI pin is the npm release in
[the profile-local install](browser-signin.md#optional-profile-local-cli-installation).
That release must provide `codex login status`, `codex debug models` and
`codex exec --json`. GitHub Copilot stays on `microsoft-copilot-sdk==2.0.6`.
Grok stays on `@xai-official/grok@1.0.112` and Kimi Code on
`@moonshot-ai/kimi-code@2.10.0`, matching
[model authentication](model-authentication.md).

See [model authentication](model-authentication.md) for adapter installation
and login. The service reports only the reader's linked or verified routes
in `subscription_evidence`. `partial` means at least one current proof is
insufficient or its last import failed. A failed import never replaces
an existing proof. Consult the matching registration's `admission_reason`,
`expires_at_ns` and `renewal_due` to distinguish a held request from a
pending renewal. A summary is advisory. Core checks the real grant again.

For a linked Codex account the service reads the CLI's own evidence.
A positive observation lasts at most ten minutes. A failed check records
its reason for up to one minute. The service rechecks near expiry and the
operator can use `subscription_check` immediately. No external JSON file
or manual observation can grant access to this route. A provider refusal
can override a recent positive observation. Unlinking disables renewal.
Snapshots read saved observations without invoking the CLI.

For the other subscription clients an operator can authorize a trusted
verifier to refresh observations while
Core runs. Supply `serve --subscription-evidence-dir "$EVIDENCE_DIR"` at
startup. Use a canonical, private directory owned by the service user
(mode 0700 on Linux). The verifier should atomically replace a regular
single-link file `<account_id>.json` (0600, UTF-8, at most 16 KiB) with
exactly the following fields.

| Key | Value |
| --- | --- |
| `account_id` | Current verified registration ID |
| `account_ref` | Verified provider identity for this registration |
| `observation` | The dated observation described below |

Use a printable `source`, `observed_at_ns` from the check, the source's
`valid_for_seconds`, `authorization` (`authorized`, `required` or `unknown`),
`availability` (`available`, `limited`, `restricted` or `unknown`) and `included_only`
(`verified` or `unverified`). `limited` and `included_only` are accepted and ignored
for admission. Keep credentials
out of these files. The trusted program must independently verify the
source and identity. Core checks the file and applies the existing policy.
It does not install the verifier or contact a provider to create evidence.

Core checks verified subscription registrations in the background, waiting
five seconds between scans. To check one configured source immediately, use
`python -B -m reef.core --root "$REEF_CORE_ROOT" service subscription_check --account "$ACCOUNT_ID"`.
A client cannot provide the file, a new deadline or a substitute account
reference. A missing or untrusted file cannot extend an existing proof.
Expired or insufficient authorization evidence holds the affected route until a current
check succeeds. A check cannot authorize a paid fallback, change a binding
or impose a subscription balance on a local model. The independent
host-capacity measurement and context-window maintenance still apply.

If a route expires, use **Authorization center** to find the owner and
the source. For `codex_cli`, restore the linked host login and recheck the
CLI. A different identity requires a separate registration. For
`private_feed`, verify that the producer checked the same provider identity,
publish a newer observation atomically, then use **Check subscription**.
For `offline_import`, stop the execution owner, use `observe-resources`
above with the observation object alone and a fresh operation ID, then
restart the service. Configure the private feed for subsequent live
renewals if needed. Recheck the registration and expiry before resuming.
Never extend an old sample by changing its timestamp or relying on a
successful device login. These checks require no inference, balance
measurement or allowance reservation.

### Worker selection

`Core.allocate_activities(requests, operation_id)` accepts independently
preauthorized work for running Habitats. Core derives the effective bindings and
feasible opportunities; clients do not supply authoritative account availability.
The allocator compares supported one-worker arrangements, with persistent member
rotation and bounded bypass. [Autonomous selection](autonomous-activity.md)
also rotates through candidates beyond the current batch and counts
deliberate waits for the candidates shown. One eligible arrangement
uses the deterministic path. Where a choice remains, the injected `DecisionModel` selects among the
feasible candidates and Core commits that grant directly when the ledger is
still current. `LocalDecisionAdapter` is the local Laya backend; another
backend uses the same commit path. Unavailable or invalid selection uses the
deterministic fallback; missing eligibility evidence still blocks the request.

Selection is followed by a transaction that rechecks the current ledger revision
and admission constraints before committing a grant. A stale selection cannot
reserve capacity. Selection, grant commitment and executor confirmation are
different observations. The adapter receives compact resource facts, not private
goals or memory. This does not create a delivery queue or promise finite waiting
time. Independently eligible human requests retain immediate refusal semantics.

Final birth admission, direct and model-assisted worker grants, worker
reacquisition, and observed capacity release share one serialized Core admission
gate. A finally approved birth gets priority when a direct registration
would use required enrollment places, registry capacity or the same
retained-storage headroom. A deferred
re-check leaves workers and model accounts available. Existing grants and
original-operation recovery keep their identities.

| Signal | Effect |
| --- | --- |
| Retained bytes plus the configured alert margin reach capacity | Core raises an operator alert. Laya sees only two flags about storage when ranking feasible allocations. |
| A requested increase exceeds remaining retained capacity | Reject that growth or new birth with `retained_storage_pressure`. At or above capacity, the snapshot also sets `pressure`. The alert margin alone does not withhold bytes. |
| Host-exhaustion containment under B49 | Freeze new admissions and dispatches until an authorized, dated safe-headroom observation. A change to retained capacity cannot lift the freeze. |

Neither storage flag alone blocks worker grants, model access observations,
reacquisition or dispatch of model, summary and tool calls. Ledger and
journal space, account eligibility, stop controls and worker supply still
apply. Sealed-member and birth-workflow obligations stay charged through
deletion authorization and decrease only after observed release.

`CoreResources.allocate_joint` applies multi-member plans as independent
original operations, not a global atomic transaction. One member's rejection or
`unknown` outcome does not roll back another member's committed grant. Unknown
portions retain their worker and account charges, and a joint-operation replay
returns the saved outcome without repeating dispatch.

The service can reuse the deployed Laya endpoint with `serve --decision-endpoint`
or `REEF_DECISION_ENDPOINT`; its endpoint remains an environment-specific setting
and is not persisted as a new provider credential. An absent endpoint leaves the
deterministic allocation path available when all required facts are present.

The existing [Laya deployment and measurements](local-decisions-benchmark.md)
remain historical dependency evidence. They do not establish live allocation
quality, VM contention acceptance or current machine headroom. The current
decision projection reports the observed model selection, deterministic
fallback, or blocked path; merely loading the model is not evidence that an
allocation was committed.

## Host pressure and the B49 stop path

`CoreService` checks available memory and free space on the Core volume before
starting the scheduler, then samples on a separate thread at one-second
intervals. Each default floor is 256 MiB. Set both to measured operating
margins for the target host. These are emergency thresholds, separate from
the deployment's estimates for worker and VM peaks.

The service freezes new work at either floor. By default it has no targets
for automatic stops. An operator can grant permission to interrupt a
particular member's activity and quit its running QEMU. Repeat
`--pressure-stop-member` in the desired order. QEMU quit loses guest RAM and
unsaved work. The following example authorizes one member for this service run.

```sh
python -B -m reef.core --root "$REEF_CORE_ROOT" serve \
    --pressure-memory-mb 512 --pressure-storage-mb 1024 \
    --pressure-stop-member "$MEMBER_ID"
```

1. The first low reading freezes new worker grants, births, dispatches and
   QEMU allocation, configuration, start and disk operations. Reads,
   original-operation lookup, settlement and stop remain available.
2. Two consecutive fresh readings below or at the same floor permit one
   authorized target per poll. Core records intent before requesting a
   60-second `host_collapse_resource_use` emergency control. QEMU quit
   requires an effective control and verification of the original VM. A
   restart never retries an unresolved stop.
3. A later measurement must exceed both floors. After a restart, the original
   floors still apply to release. Only current thresholds and current
   permissions can authorize another stop. For each attempted stop Core
   also checks local worker quiescence and the original VM's stopped state.
   An interrupt receipt, an unknown QEMU state or a failed or stale probe
   cannot establish release. An operator's safe-headroom assertion cannot
   override pending checks. Independent freezes remain in effect. Uncertain
   provider calls and retained disk bytes stay charged under their normal
   rules. Core does not start stopped VMs when pressure clears.

Inspect `service snapshot` for `host_pressure`, the last measurements,
the number of pending stops and the first unresolved target. Inspect
`resources.admission_frozen` for the effective admission state. During
`awaiting_release`, check the target member and original VM before deciding
on manual containment. During `unavailable`, check the host metrics and
ledger storage. Polling cannot guarantee containment of an abrupt outage
or a full filesystem that no longer accepts control writes.

Run the offline drill with `python -B -m unittest tests.core.test_host_pressure`.
It injects memory and disk pressure, holds a model reply, loses a QEMU quit
acknowledgement, reopens the service and checks release against the original
VM. This exercises real Core journals and a substitute QEMU driver. Native
limits and response times still require measurement on the deployment host.

## Reads, events and stop

Trusted embedding applications use the public `reef.core` package:

| Interface | Meaning |
| --- | --- |
| `Core.configure_resources(supply, operation_id)` | Record a finite authorized worker envelope with source/time; retain existing commitments |
| `Core.check_resources(peaks=None)` | Preview a proposed worker supply, its effective limits and headroom |
| `Core.measure_resources(operation_id, peaks=None)` | Record a worker envelope based on available CPU, RAM, calibrated peaks and reserves |
| `Core.observe_resources(account_id, observation, operation_id)` | Import independently trusted route evidence for a saved registration |
| `Core.resource_snapshot(member_id=None)` | Read current accounting; a member projection excludes other members' private activity |
| `Core.resource_events(cursor, member_id=None)` | Read bounded versioned changes without inference; an expired cursor requires a new snapshot |
| Service `resources` / `resource_events` | Protected operator reads, optionally selecting a member |
| Member `resources.read` / `resources.events` | Read-only capability scoped to that member |
| Service `activity_stop` | Submit `member_id`, a fresh command `operation_id`, and exact original `target_operation_id` |
| Service `lookup` | Recover the original command receipt after an uncertain acknowledgement |

The desktop exposes resources under **Accounts and resources**. **Members** shows
the selected activity's elapsed duration and **Stop current activity**. The button
captures the displayed original activity ID. A stale click cannot target a newer
turn, and duplicate clicks or lost replies do not generate replacement commands.

Stop takes effect at the same ordering point as dispatch admission. Work admitted
earlier remains attributable; no new model, compaction or tool permission is
granted after an effective stop. The UI distinguishes requested/stopping, ended,
and recovery-needed evidence. Repair or resume cannot revive an effectively
stopped turn. This adds no permanent pause to future independently admitted work.

## Turn policy, storage and migration

New Core-managed turns snapshot `max_elapsed_seconds=None`,
`max_model_steps=None`, `max_tool_calls=None` and `max_journal_bytes=None`.
The previous 256 MiB execution pool, 16 MiB management budget and their
SQLite page limits are removed. A short request no longer consumes a
128 MiB claim. Request timeouts, tool safeguards, context limits and
chat deadlines still apply.

Members decide how to size or split their work. The read-only `resources.read`
capability reports `turn_policy.max_tool_calls` as null for new member turns,
including on an older connection. It reports `journal_storage.planning` as
`member` and `journal_storage.available_bytes` as an estimate or null when
unavailable. No planning command or advance declaration is required.
Core does not size a future model response or tool result for a member.
The observation confers no grant and applies across local and hosted routes.

Core checks actual storage before recording a new turn and again before
dispatching a model, summary or tool. The estimate accounts for SQLite
capacity, active row rollback space, existing manager output obligations
and the control margin. A paused turn releases its active rewrite allowance.
A safe hold with no outstanding permission or control also releases the
manager output estimate. Original evidence and unresolved obligations remain.
New work can fail
before execution. An admitted turn can enter `held` with
`turn_storage_unavailable`. An authorized resume checks storage again.
Settlement, reconciliation, expiry and interruption remain independent of
new-work admission. A concurrent writer or an unusually large reply can
still exhaust storage. Preserve uncertain outcomes and never replay an
effect to recover missing evidence.

The first backend open upgrades v1/v2 harness stores to v3 transactionally.
Upgrade all writers and maintenance processes together. Older clients cannot
maintain split audit data. Preserve a consistent pre-upgrade backup and
reconcile later effects before any rollback. The active row keeps the working
context and original dispatch identities. Prior step payloads, finished
compaction details and replaced memory context can live in separate rows of
the same database. Trusted inspection verifies and rejoins them. Source
expiry or [ordinary Core settlement](private-chat.md#ordinary-working-content)
removes the parts in the same transaction as the working copy.
SQLite record limits, memory and disk space remain real constraints.

Unfinished durable turns retain their original settings, elapsed origin,
operation history and usage. Resume does not replenish or silently remove a saved finite
time/count policy. New unlimited settings apply only when a new turn is created.
Stopping remains available independently of a total deadline. The existing
foreground caller wait is separate from this policy. `Core.brain` defaults to
waiting for the original result; a legacy finite wait argument does not cancel
the turn. Use the background service when the client needs a bounded wait and a
durable receipt. The desktop never cancels merely because it stops waiting.

### Resource ledger headroom

Core checks free space when building feasible choices for Laya and inside
the admission transaction. It also measures the live SQLite tables and
indexes in bytes. `ledger_storage` reports the following independent facts.

| Field | Meaning |
| --- | --- |
| `file_bytes`, `reusable_bytes`, `occupied_bytes` | Database pages, freelist pages and the difference, each multiplied by the page size. The file includes history. |
| `active_bytes` | Pages used by the working tables and indexes, including pending effects, receipts and the event window. Without SQLite DBSTAT, Core conservatively charges all occupied pages. |
| `active_limit_bytes`, `active_admission_bytes` | 16 MiB engineering budget with routine admission stopping at 12 MiB. The remaining 4 MiB is for control writes. The old whole-file limits stay null. |
| `warning_bytes`, `alert` | Warning at 80% of the active admission threshold or low physical headroom. |
| `free_bytes`, `reserve_bytes`, `write_margin_bytes` | Measured free disk space, 4 MiB plus one page per open grant and unsettled dispatch, and 256 KiB for the next write. |
| `archive_valid`, `archived_receipts`, `recovery_required`, `reason` | Manifest status, sealed entry count, persistent maintenance requirement and current storage barrier. |

The byte margins are admission checks. They do not preallocate filesystem
blocks or prevent a concurrent writer from filling the volume. Archive
growth consumes real free space and has no separate fixed size limit. Plan
disk growth from `file_bytes` and `free_bytes`. Monitor these separately
from the worker supply, `admission_frozen` and `retained_storage.pressure`.
A host freeze blocks new execution. Retained pressure blocks additional
retained bytes. Neither changes the archive or clears its gate.

Unknown or insufficient disk space blocks new commitments and dispatches
until a healthy measurement. Stop, original lookup and settlement retain
priority. A resource refusal that cannot fit in existing pages under disk
pressure retires the request prefix. Core returns `unknown` with
`resource_refusal_unrecorded` if it cannot preserve the fingerprint. The
retired ID cannot be resubmitted. An exhausted active ledger requires
explicit recovery even after compaction. Laya cannot authorize maintenance.

### Upgrade and capacity recovery

Stop the service and other writers. Take a consistent private backup of the
whole profile before upgrading. On first open the upgraded stores install
SQLite schema version 1, a `receipt_archive` table, a manifest and a combined
`receipt_history` view in each original database. An old permanent closure
survives startup. Use the private operator CLI on the profile host.

```sh
python -B -m reef.core --root "$REEF_CORE_ROOT" resources
python -B -m reef.core --root "$REEF_CORE_ROOT" recover-ledger-capacity --store resources --authorize
python -B -m reef.core --root "$REEF_CORE_ROOT" recover-ledger-capacity --store service --authorize
python -B -m reef.core --root "$REEF_CORE_ROOT" resource-operation-id
```

Select each affected store separately. Skip the service command on profiles
that have never run the service. The trusted API is
`Core.recover_ledger_capacity(store, actor={"kind": "human"})` for the local
administrator. Both paths require exclusive execution ownership. No remote
service method or automatic restart authorizes recovery.

Allow free space for the control reserve, write margin and twice the live
bytes for copying and rollback. The writer checks the SHA-256 chain and
count before sweeping eligible records. Each batch is read back and
compared before source removal. The writer verifies the complete chain
again and checks remaining capacity before committing. The reply reports
`before`, `after` and the number archived. Repeating maintenance with no
new candidates moves zero entries. A legacy closure also requires a new
operation prefix. Save the new prefix only for genuinely new work.

If capacity is still insufficient, add disk space or reconcile outstanding
original effects and repeat the authorized check. An interruption rolls back
uncommitted changes. After an uncertain commit inspect the original IDs and
the storage snapshot. A missing or damaged archive needs a verified,
consistent restore. Keep the files for investigation and leave admission
closed. The chain detects accidental changes and omissions. Anyone able to
replace both database and manifest can forge a consistent pair.

For rollback, stop all writers and restore the matching pre-upgrade profile
and code together. An older build reads only the live table and can miss
archived refusals. Never rewind past newer external effects without first
reconciling those effects and their original IDs.

### Activity history

Routine cleanup runs as an activity's end event leaves the existing
2,048-event window when there is headroom. The operator can also run
`compact-resources` to sweep eligible detail, including older ledgers.
Only ended activities with a released worker, settled dispatches and no
unconfirmed joint handoff qualify. Active, held, unknown and unreconciled
work remains fully charged according to its original state.

Cleanup retires settled dispatch rows and the full grant from the active tables.
The archive retains the original request fingerprint, terminal status and
attribution. For human activities, a private record in the same sealed row
keeps the execution identity, generation, account binding or direct
connection ID, and each dispatch ID, kind and state. This allows the
service to reconstruct a lost final
acknowledgement even if rotation runs first. The record contains no prompt,
tool payload or model output. It is omitted from normal lookups and recovery
exports. A legacy proof missing this evidence cannot establish completion.
Linked control and allocation receipts reflect the end state. A late stop
of that exact ended activity acknowledges the original without affecting
a newer worker. Its own receipt must match the stop command, target and
member. The explicit sweep also archives prior terminal proofs and
independent final receipts, including refusals. Original lookups,
conflict checks, scoped deletion and recovery capture include both tables.
The ledger can reuse empty pages without shrinking
the file or returning space to the operating system.

Use the private operator CLI to inspect ended activity IDs, including those
already compacted. Pass the returned `next` value to `resource-history --after`
for another page. These commands do not invoke a model.

```sh
python -B -m reef.core --root "$REEF_CORE_ROOT" compact-resources
python -B -m reef.core --root "$REEF_CORE_ROOT" resource-history
python -B -m reef.core --root "$REEF_CORE_ROOT" preview-resource-deletion \
  --activity-id "$ACTIVITY_ID"
```

Full deletion is optional and limited to the resource ledger. Stop the
execution owner first. The authorized human selects exact original activity
IDs by repeating `--activity-id`, inspects the preview and separately
authorizes the same selection with the returned `confirmation` value.
The trusted Core interface uses `delete_resource_history(activity_ids, actor=...,
confirmation=...)`. Omitting confirmation only previews the selection.

```sh
python -B -m reef.core --root "$REEF_CORE_ROOT" delete-resource-history \
  --activity-id "$ACTIVITY_ID" --confirm "$CONFIRMATION"
```

Core checks administrator authority, archive integrity and recovery
dependencies on both preview and confirmation. It rejects a changed scope
or revision, unconfirmed settlement and outstanding recovery evidence.
A `known` run or resume receipt without a recorded turn state stays live
and blocks deletion of the original activity's evidence.
One transaction retires the old request prefix
before deleting the selected activities, their associated receipts and
events, including the minimal proofs. A shared plan retains its other
outcomes. Failure rolls back the entire change. Refresh expired event cursors
from a new snapshot. The operation provides logical deletion in SQLite and
does not guarantee physical media erasure.

### Fresh IDs and upgrades

Use `Core.resource_operation_id()` or the `resource-operation-id` command
for each **new** resource request, including activity, allocation, stop,
resume, supply and observation commands. Keep that ID for the same request.
Never assign a new ID to retry a refused or uncertain request.

An unrotated ledger accepts the existing 32 lowercase hexadecimal digits.
After a full deletion, authorized recovery of a permanently closed ledger, or a
pressure refusal that cannot fit in existing pages, new IDs must start with
the current `operation_prefix` from the resource snapshot. The issuer combines
that 12-digit prefix with 20 fresh hexadecimal digits. The first rotation
chooses a range disjoint from recorded legacy requests. The old permanent
latch did not save every denial, so previously unsubmitted IDs also expire.
Custom clients must refresh the prefix before issuing new work.

Existing receipts and grants remain available under their original IDs.
The desktop, chat and autonomous issuers use the current prefix for new
commands. A pending autonomous source still needs its original custody check
and claim. A held turn needs a fresh resume command targeting the same
original turn. The creator or [Core's recovery scheduler](desktop-service.md#continue-a-paused-activity)
can issue this control. Switching prefixes does not authorize another invocation.

## Verification boundary

Offline tests cover legacy ledger migration, storage pressure and reopening,
history compaction, scoped deletion and rollback, same-account contention, duplicate/replayed operations,
scoped reads, stale selection, provider restrictions, no-total-deadline behavior,
normal/compaction/tool dispatch ordering, stopped-turn recovery, and desktop
original-ID handling. Lifecycle fixtures also cover birth-priority admission,
host-exhaustion freezing, observed-release accounting, independent joint
outcomes, target-queue precedence, requester invalidation, simulated-clock
reminder/timeout behavior, retained-storage pressure, and owner-only governance.
No provider request, native VM execution, Linux package installation, real
mailbox delivery, or service deployment follows from running those tests.

Before real activity is enabled, confirm the linked identity on the exact
registration/route, measure the target host, exercise allocator contention, and
complete the native desktop/service acceptance in [the service guide](desktop-service.md).
Missing authorization is visible as blocked or unknown. A missing balance is not
an admission failure and is not an invented balance or an automatic paid fallback.
