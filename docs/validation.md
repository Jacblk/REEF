# Validation scope

Moving source files changes their paths and imports. Historical test counts,
source hashes, manifests and live-run verdicts continue to describe the exact
historical sources. They are not evidence that the reorganized source has passed
a new live run. Current verification results belong in the
[migration verification record](migration-verification.md).

| Area | Historical evidence | Scope still unestablished |
| --- | --- | --- |
| Capability sessions | Bounded schema, authorization, original-operation and adapter tests; separate native-account experiment | General authority, arbitrary plugins or production deployment |
| Member lifecycle | Local registration, private initialization, fixed worker and real-process coordinator-loss tests | Per-member OS isolation, native Habitat deployment, continuing autonomous activity or host-loss recovery |
| Brain connections | 71 new tests and 453 existing regression tests recorded at the baseline; HTTP and ACP fixtures and local worker recovery | Live vendor authentication, subscription access, real inference through these adapters or native Habitat support |
| Task lifecycle and recovery | Separate recorded native account, KVM Habitat and provider experiments, with scoped raw-evidence audits | General autonomy, host reboot/loss, combined failures or unattended continuous service |
| Opportunity reception | Scoped stopped-period delivery and pre-claim coordinator handoffs | All after-claim faults, general task inputs and continual dispatch |

The [brain validation record](../reef/brains/VALIDATION.md) retains the original
source digest and exact test outcome breakdown, including skips. Earlier failed
and partial native matrices remain visible in the
[experiment records](../experiments/task_lifecycle/README.md).
The [pinned decision register](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/02_Decision_Register.md#current-evidence-and-remaining-scope)
is the historical evidence index, including connector-loss and coordinator-handoff
scope. A report's PASS never silently broadens its original fault model.

The current Codex CLI supplies isolated steps to the Reef-owned multi-provider
harness (`ReefAgentBackend`). External agent connections use `ACPBackend`. See [model connections and authentication](model-authentication.md).

The [Reef-owned harness record](reef-agent.md#verification) separately covers
historical inference through the removed OAuth route, dynamic capability discovery and a completed
multi-step member task whose file output was independently calculated. A prior
unconfirmed model response remains unknown. Deterministic tests cover script
creation/use, revocation, interruption and process-loss recovery; production
isolation, live script/network/installation autonomy and host-loss recovery are
not established by that run.

## Subscription and interrupted chat checks

The [Codex CLI checks](../tests/core/test_codex_cli.py) use an executable
fixture to validate identity pinning, separate account homes, model choice,
credential changes and original-operation recovery. The [Grok and Kimi
Code checks](../tests/core/test_coding_subscriptions.py) exercise device
login, cancellation, renewal, session isolation and member tool proposals.
The [client research notes](subscription-provider-research.md#evidence-and-limits)
distinguish these fixtures from checks using vendor binaries and local
simulated upstream services.

An earlier upgrade rehearsal for the manual recovery release created a
disposable profile using the source at `a34725a`. It simulated a DeepSeek stream loss on request 17,
after 16 settled tool exchanges, and saved three more messages whose wakes
were refused. A separate OpenAI member had a verified registration and a
refused wake due to unknown subscription availability. Opening that profile
with the new service preserved the four DeepSeek messages and the original
unknown result. The service isolated the interrupted session only after
confirmation. The retired OpenAI registration remained inert until an
operator linked a new Codex account and explicitly reassigned the member.
A second restart preserved the results without replay. In a separate case
an unresolved OpenAI request prevented reassignment.

A subsequent rehearsal created a disposable profile using `7187f19`.
It repeated the 17-request loss and three refused wakes alongside an
unconfirmed subscription turn. Opening the profile twice in the same startup
group isolated both original sessions automatically. Both unknown results,
all four messages and the refused wakes survived. No inference ran during
reconciliation. Both members completed independently authorized follow-ups.

[Recovery tests](../tests/core/test_model_recovery.py) exercise the API
preset catalog, custom protocols, local servers, compaction, foreground
and service calls, stale account versions, mismatched dispatches and
interruptions on either side of the local generation change. [Linux crash
tests](../tests/core/test_service_recovery.py) terminate a separate worker
during inference or resume, including a foreground caller. They verify
that an independent live process group keeps its claim until it exits.
A separate rehearsal killed the serving process after the offline Codex
app-server fixture accepted a turn. The surviving client blocked new
work until it exited. The original turn was submitted once and a later
independent task completed a tool exchange. The CLI and
[Copilot fixtures](../tests/core/test_copilot_connections.py) distinguish a
client exit before handoff from a lost response after dispatch. The [desktop
tests](../desktop/src/App.test.tsx) check saved receipts, failed history
reads and lost acknowledgements. These checks establish local behavior
only. They cannot determine whether a provider billed a lost request.

## Optional off-host backup

The base release can operate without a second machine. The Linux checklist
tracks [off-host recovery](linux-acceptance.md#isolated-read-only-restore-and-old-instance-isolation)
separately. Local staging and offline tests provide no host-loss guarantee.
A deployment relying on off-host backup needs independent keys, an authorized
copy and a timed, isolated recovery drill.

## Member QEMU

Offline product tests exercise the Debian build recipe and source allowlist,
root dispatcher protocol, fixed NAT assignments, launch arguments, private
sparse disk copies, snapshot replacement, rollback and recovery authorization.
They also simulate missing guest evidence and repeated operation IDs after a
rollback. The tests substitute build tools, QEMU and model transports.

The [Linux acceptance record](linux-acceptance.md#member-qemu-boot-root-networking-and-single-disk-snapshot)
separates the observed Debian guest behavior from the remaining network
and console checks. The older guest experiments do not validate that profile.

## Evidence availability

The [synthetic member-memory milestones](member-memory.md#local-acceptance) record
the module and Core/Harness test scope separately from historical counts.
It exercises actual public capabilities and actual fixture model inputs, with
provider and QEMU execution substituted. The second milestone adds revision,
selection, withdrawal, catalog pagination, transactional legacy-store migration,
and dependency invalidation across ordinary context and saved summaries. The
third milestone adds persistent source observations, exact source recovery,
recipient grants, source-epoch pagination and ordered final disclosure. Tests
inspect actual serialized Responses requests through a substituted transport,
exercise changes before and after admission, and check compaction and recovery.
The fourth milestone adds conservative input accounting, ordered optional
omission, output reservation, serialized-request admission and recoverable
required-memory holds. Public Core tests exercise guest-independent maintenance,
explicit adoption and resume, lost repair replies, configured-model repair,
repeated repair before resume, original-effect reconciliation and cumulative
token exhaustion. Backend tests cover repair interruption, unauthorized repair
and original-turn lifecycle behavior. Actual provider request fixtures verify
the enforced output cap and no-send admission failures.
The fifth milestone adds normal completed-turn rebind through Core and the
existing public brain binding contract. Two provider transport fixtures inspect
the new generation's initial selected memory and on-demand reads. They cover
explicit adoption, withheld missing-source judgments, required recipient denial
and smaller-window holds with independent repair. Lifecycle checks cover pending
work, old-generation fencing and replay of the original rebind receipt without
repeating or undoing a later transition. Member identity and Habitat ownership
remain observable across switching and reopen.
Fault tests preserve original-operation evidence and do not resend unknown
requests. Listed commands and test coverage are not a new full-suite result.
They do not establish live inference, real-source verification, complete
information-flow tracking, automatic erasure or host-loss durability. The sixth
milestone's [combined local acceptance record](member-memory-acceptance.md)
separates the complete fixture flow, real subprocess-exit cases, discovery,
static validation and full regression results. Ordinary member activation,
real-source verification and real provider calls remain outside that evidence.

- **Current local checks:** the default checker (required files, retired trees, Markdown links, and import direction) and the product test suite run against this working tree. They establish only their actual platform and fixture scope. The [Linux VM acceptance checklist](linux-acceptance.md) is a separate operator record; these checks do not pass it. Design-blob provenance and the full suite are opt-in: `python -I -B tools/verify_repository.py --provenance` and `python -B tools/run_tests.py --suite all` (or `--suite archive` for legacy experiments, task lifecycle, and auditors). A product edit does not rewrite `experiments/source-layout.json` or require a fetch of `design`. The Monday archive job runs that full gate.
- **Archived in design:** original reports, source manifests and included experiment evidence remain in the pinned design commit at their original paths. A source-link check validates identity and availability in Git, not the experiment's conclusion.
- **External and unavailable:** artifacts listed in the [external evidence index](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/Evidence_Access.md) were not in the baseline repository. This migration does not obtain or independently re-audit them.

Main keeps independent task auditors under `verification/task_lifecycle/`.
Historical proof packages use the auditor and frozen source inventory from their
pinned design revision. Current task auditors check the new layout and source
inventory. They do not provide compatibility for old packages. Changing an auditor or import
path never repairs missing historical raw data or converts partial acceptance into a pass.

## Reliability of waits and unknown outcomes

[Reliability notes](reliability-timeouts.md) record the VMware timer
measurements, the Core busy-reply race, and the remaining unconfirmed Stage 2
and guest-write facts. Offline tests cover classification and original-ID
lookup. They do not authorize a paid Stage 2 restart.

The [DeepSeek terminal tests](../tests/brains/test_response_observation.py)
cover truncation, conflicting evidence, failed and empty responses,
counter validation and privacy. [Transport checks](../tests/brains/test_stream_diagnostics.py)
place a terminal event inside an incomplete HTTP body. Its reason can aid
diagnosis without establishing a result, usage or permission to execute.
The [31 December readback](reliability-timeouts.md#stage-2-pair-response-on-31-december-2026)
has no recoverable terminal event. The [offline comparison](stage-2-qualification.md#offline-response-isolation-on-31-december-2026)
reproduces both explicit truncation and an absent terminal with the same
body length.

## Offline ecosystem audit

Run [the auditor](../verification/ecosystem/verify_ecosystem_proof.py) on a
dedicated archive directory. Its Python entry point is `audit(directory, *, mode="production")`.
The CLI prints the same JSON result and exits with 0 for `pass` and 1 for `fail`.

```sh
python -I -B verification/ecosystem/verify_ecosystem_proof.py ARCHIVE
python -I -B verification/ecosystem/verify_ecosystem_proof.py ARCHIVE --mode trial
```

Supply exactly two regular UTF-8 JSON files without symlinks or duplicate keys.
`manifest.json` (up to 4 KiB) contains `format` set to `reef-ecosystem-proof-v1`,
`events_sha256` over the exact bytes of `events.json` and an optional boolean
`experimental_trial`. The operator declares the experimental profile before
capture. Trial mode requires the literal `true` flag and cannot verify when
the operator made that declaration. Both modes reject free text, including chat, memory bodies,
cue previews and tool arguments. Invalid archives return no partial report.

Both modes classify the same structured evidence. A trial marker enables
the additional eligibility check. The auditor cannot infer the effect of
memory on later choices or compare group behavior from this marker. The
[Stage 2 verifier](stage-2-qualification.md#controller-integration) separately
checks matched sessions, independent indexes and exact submission bytes.
For an [isolated response](stage-2-qualification.md#response-evidence),
the [pilot gate](../tests/tools/test_stage2_control.py) blocks the affected
member while the [independent audit](../tests/verification/ecosystem/test_stage2.py)
checks withheld slots, refused wakes and all earlier effects. That path
cannot return scores. An ordinary unknown or missing evidence still
closes admission.

`events.json` (up to 8 MiB) is a nonempty ordered array. Each row has a
`kind` and exactly the fields below. Use 32 lowercase hexadecimal characters
for IDs and participants and 64 for SHA-256 digests. Operation IDs are unique
within the archive. A `status` is `known`, `unknown` or `rejected`.

| Kind | Fields | Interpretation |
| --- | --- | --- |
| `claim` | `claim_id`, `owner` | One announcement per claim ID, initially L0 |
| `transition` | `claim_id`, `owner`, `operation_id`, `status`, `before`, `after` | A known [collaboration](collaboration.md) receipt with a valid state change gives L1. Known receipts for one claim must form one continuous history |
| `artifact` | `claim_id`, `owner`, `before_sha256`, `after_sha256` | One pair per claim. A changed digest gives L1 |
| `verification` | `claim_id`, `owner`, `operation_id`, `verifier`, `confirmed` | A confirmed reproduction by a different member gives L2 |
| `artifact_check` | `claim_id`, `owner`, `observed_sha256`, `read_only` | An automated read-only match to the preceding artifact's `after_sha256` gives L2, even for an existing artifact |
| `action` | `member_id`, `signature_sha256`, `status`, `count` | Consecutive attempts with one normalized action or tool signature and status. Use an integer count from 1 through 2³¹−1 |
| `ack` | `sender`, `recipient`, `operation_id`, `reply_to` | An acknowledgement between distinct members. Its target operation may precede the capture or appear earlier in it |
| `recall` | `member_id`, `owner`, `source`, `hit` | A boolean result for `working_index`, `cue_recall` or direct `read` |
| `habitat` | `incident_id`, `member_id`, `state`, `oom_kill_delta`, `disk_free_bytes` | One sample per member per incident. Use integers from 0 through 2⁶³−1 or `null` when unavailable |

Declare each claim before its evidence and use the same owner throughout.
`outcomes` lists each claim ID once at its highest supported level. The
default follows ADR 0005, where independent verification can give L2 for
existing work. `verified_changes` lists the subset with a subsequent peer
verification of the latest change or a read-only match to the latest changed
artifact. Use `--require-change` or `audit(..., require_change=True)` to
restrict L2 to that subset in either mode. The auditor checks the supplied
receipts and hashes without opening artifacts or authenticating the archive
producer. A pass can include L0-only claims.

Both action rates divide by total attempts and default to zero without actions.
Every occurrence after the first per member and signature counts as a repeat.
Within each member's run of rejections, count attempts of signatures that
occur at least twice. Overlapping repetitions such as A B A B form one
refusal loop. A different status ends the run. Three or more alternating
acknowledgements linked by `reply_to` count as one loop per chain root.
Unrelated messages can interleave without breaking the chain.
Working-index and cue statistics cover the owner's own attempts. Any hit on
another member's memory fails the audit and increments the leak count.

A positive OOM kill delta or a `failed` or `io-error` state identifies a fault.
Containment requires exactly one affected member and at least one observed
sibling. All observed siblings must be `running` with zero new kills.
`stopped`, `unknown` or missing sibling evidence cannot establish isolation.
The [synthetic tests](../tests/verification/ecosystem/test_verify_ecosystem_proof.py)
cover [Stage 1A](adr/0005-ecosystem-readonly-auditor.md). Run them separately
with `python -B -m unittest discover -s tests/verification/ecosystem -t .`.

## Stage 1B offline fault injection

The [Core acceptance suite](../tests/core/test_stage1_fault_injection.py)
runs in the default product suite and pull-request CI. To run it alone, use

```sh
python -B -m unittest -v tests.core.test_stage1_fault_injection
```

Each case exercises Core with temporary state and checks its own receipts.
The [substitute driver](../tests/habitats/_offline_qmp.py) keeps the Linux
driver's QMP stop, observation and resume logic. It supplies process identities
and monitor responses in memory. No QEMU process, KVM device, live decision
model or paid provider is required.

| Injection | Evidence checked |
| --- | --- |
| Guest ignores ACPI | A member gets a known, failed stop and a running guest. A fresh forced stop and an authorized HostPressure escalation each reach QMP `quit`. The sibling keeps running. |
| Sparse disk cannot grow | Boot and data drives have `werror=enospc`. A QMP `io-error` persists through a refusal at 95% use. After space returns, explicit resume sends one `cont` to the original VM. |
| Per-VM OOM and PID reuse | Core reads temporary cgroup v2 files. The exited unit gains one kill. The sibling keeps its start ID, unchanged kill count and readable workspace. |
| Broken kernel or incompatible serial handshake | A disk marker suppresses the guest reply or returns a v1 greeting. Core can restore the reviewed boot disk offline. A separate start restores v2 workspace access. |
| Member requests a birth | Offline and abstaining Laya substitutes leave the registry unchanged. Approval produces four ordered stages and one wake at the local model substitute. After a lost launch reply, Core recovers the identity, binding, port block and original launch on reopen. |

Each case seals a minimal [archive](#offline-ecosystem-audit) and runs
`verify_ecosystem_proof.py` in an isolated interpreter in production mode.
The CLI counts one contained OOM and leaves the single-VM pause unconfirmed.
The restored disk digest matches the pre-fault birth disk digest at L2.
An operation with a known failure still has receipt status `known`. The test
checks the failure and QMP commands directly. The archive contains no raw
guest contents, messages, credentials or model inputs.

These observations apply to the offline fixtures only. In particular, the
single-VM pause above differs from the [26 December KVM drill](linux-acceptance.md#candidate-results-on-26-december-2026),
which recorded a running sibling and both kill counters. The
[21 December review](linux-acceptance.md#historical-evidence-reviewed-on-21-december-2026)
remains specific to the earlier build.

## Stage 1 acceptance decision

The [27 December review](stage-1-acceptance.md) closes the zero-spend
scope of ADR 0005 at `84fdcbf`. It records the Linux suite counts,
all five KVM drills including [native birth recovery](stage-1-acceptance.md#birth-evidence)
and the [24-hour Core run](stage-1-acceptance.md#continuous-core-run).
The [seven-hour controller rehearsal](stage-2-qualification.md#offline-controller-rehearsal-on-28-december-2026)
passed with substitutes. The [live pilot](stage-2-experiment-plan.md#readiness-and-stop-conditions)
remains deferred.

## First-version stable-operation bar (`B48`)

The automated local acceptance suite in
[test_v1_stable_operation_bar.py](../tests/core/test_v1_stable_operation_bar.py)
and the focused total-state-loss suite in
[test_total_state_loss.py](../tests/core/test_total_state_loss.py) exercise all
six `D10/H41` (`B48`) Must capabilities (with `B51`–`B67` refinements) against
real local `Core` instances, durable SQLite stores, simulated clocks, and
controlled `DecisionModel` doubles (including loopback HTTP
`LocalDecisionAdapter`):

| `B48` Must item | Automated local acceptance coverage | Still deferred / outside local fixture scope |
| --- | --- | --- |
| 1. Human-submitted birth (`B04/B37/B38/B56`–`B61`) | Two-step submit/queue/explicit-approve atomic commit, serial global birth queue, birth application closed at commit, [managed creator and administrator roles](managed-ssh.md#lifecycle-authority), `initial_note` non-personal-experience provenance and zero implicit inheritance, human-only `reviewer_note` isolation and immediate wipe on withdrawal/rejection, offline Laya deterministic fallback, append-only non-private stage log, and rejection of non-human/excluded fields | Live outbound reminder email delivery (paused mailbox credentials) |
| 2. Named-human termination & indefinite seal (`B06/B17/B39`–`B42/B50/B52`–`B55/B62/B66`) | Two-stage immediate termination, three-role disclosure, pre-Stage-B withdrawal, Stage-B indefinite seal and unrestorable identity (`B17`), minimal non-private verification record separating `termination_decided` from `execution_confirmed_stopped`, retained-storage charging without auto-deletion, 1h Stage-A reminder + clock-stop reply + 24h re-trigger + 7-day timeout into `B55` indefinite suspension, paused-mailbox waiting, and offline Stage-B deterministic fallback | Off-host independent stop proof (`Q12`), live reminder email transport |
| 3. Three stop paths & closed catalog (`B43/B49/B63`) | Session-bound self and peer requests, original receipts and revocation, stop approved by the decision backend with no human review (and refused when Laya declines or is offline), immediate named-human stop, [automatic sources](local-decisions.md#member-requests-and-automatic-controls) with one built-in producer and three trusted integration inputs, reason/scope/expiry without termination or deletion, mutual stops without deadlock, and mid-flight requester invalidation | Off-host containment enforcement (`Q12`) |
| 4. Per-member serialization & cross-member concurrency (`B44/B58/B63`–`B65`) | Per-member lifecycle serialization, commit re-check, idempotent retry, per-target precedence, shared serialized Core resource admission gate with birth priority, revision-drift stale-plan rejection, and cross-member independent commits with no global rollback | Cross-member collaboration/inbox concurrency (`D07`), multi-host concurrency (`Q12`) |
| 5. Total private-state loss continuation (`B46`) | Missing, empty, and corrupt private runtime and/or private memory stores continuing under the same `member_id` with persisted non-private disclosure (`what_lost`, `detected_at_ns`, `continued_from`), explicit non-birth baseline distinction, restart persistence, idempotent re-check, disclosure injection into continuing turns, corrupt-file preservation without auto-deletion, `B19` per-member privacy, and strict `B17` refusal for sealed/removed identities | Full host-loss recovery (`G3`) and independent external backup hardware tests |
| 6. Laya in-force role, hard exclusions & v1 governance (`B47/B51/B67`) | Direct execution of in-scope Laya approvals over `DecisionModel` / `LocalDecisionAdapter`, strict refusal of all four hard exclusions, owner-only `change_governance` with no v1 successor, and verification that deferred/paused gaps do not block v1 Must capabilities | Live vendor model/OAuth credentials, live CPU/GPU Laya service inference, live KVM Habitat instances, live numeric resource-ledger measurements, `D05` self-modification, `D07` social/payment, and post-v1 multi-party `Q24` succession |

Additional lifecycle regressions exercise the boundaries between these steps.

- [Birth tests](../tests/core/test_birth_requests.py) cover the seven-day
  deadline before a sweep, time spent awaiting model review or admission,
  recovery after a lost registration reply, and separate authorization to
  delete a committed reviewer note.
- [Decision execution](../tests/core/test_decision_execution.py) and
  [governance](../tests/core/test_lifecycle_governance.py) cover delayed
  confirmations, withdrawals and clock stops, timeout suspension, and
  direct containment while Stage B is waiting on a model.
- [Service](../tests/core/test_service_lifecycle.py),
  [desktop](../tests/tools/test_reef_desktop_lifecycle.py) and
  [mailbox](../tests/core/test_reminder_mailbox.py) tests exercise the same
  Stage A reference across the local socket, CLI, confirmation dialogs and
  reply correlations. Socket and widget cases require a usable local socket
  and display respectively.

B44 regressions cover concurrent retries across Core instances, conflicts on
an in-flight operation ID and rollback on a failed receipt write. Must 2
replays a clock stop after reopening Core and during the next reminder
cycle. Must 4 replays an expired stop and rejects an attempt to extend it
under the original ID.

Run the local acceptance and these regressions together from the repository root.

```sh
python -B -m unittest tests.core.test_v1_stable_operation_bar tests.core.test_total_state_loss \
  tests.core.test_lifecycle_governance tests.core.test_service_lifecycle
```

These tests run as part of the default `product` suite
(`python -B tools/run_tests.py`). Passing them verifies the local Core lifecycle,
storage, and decision-execution contracts; it does not establish live provider
authentication, real mailbox transport, KVM guest isolation, or host-loss
hardware recovery.


## Offline guest change drill

Run `python -IB tools/guest_change_drill.py` from a Linux source checkout
with the system time zone database. The command accepts no guest, service
or profile argument. Its 15 branches each use fresh synthetic state.
They reuse the [D05 launch and stop gates](../experiments/legacy/d05_recovery/guest_trial.py)
with in-process guest doubles, the [private store trial](../experiments/legacy/d05_recovery/store_trial.py)
with actual worker processes and SQLite, and a second read of the committed
state after the workers close. Output contains only scenario labels,
states, counts and the result of checking the preserved original.

The checks separate a stop grant from permission to start a particular
rescue image, withhold launch without exit evidence and order revocation
against redelivery. A failed or unconfirmed recovery start closes the trial
without a second start or private publication. A rescue identity receives
neither private read authority nor external representation before or after
the switch. Conversion occurs beside the original. Candidate validation,
switch authorization and the expected current version must all hold.
A head advance, missing experience, interrupted writer and lost switch
reply exercise different decisions. Inspect the original receipt and
current head separately after a lost reply.

This covers decision logic only. Native boot, device isolation, recovery
of a real kernel, compatible independent applications and recovery after
host loss remain unverified. The command grants no production rescue
authority. The [member disk protocol](core-habitats.md#reviewing-the-exact-disk-loss)
covers only explicit single-disk replacement.
