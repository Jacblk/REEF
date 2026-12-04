# Integrated task lifecycle: verification status

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/LIFECYCLE_RESULTS.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.
> Do not run `prototypes.*` from this tree. Current registry command: `python -B -m reef.members`. The path under development is `python -m reef.brains.agent`.

**Status: one frozen, bounded three-visit lifecycle passed live acceptance.**
The successful OpenAI run completed through three actual B Habitat visits, two
original wake-up claims and one provider submission. Its independent verifier
passed all five gates. Three earlier live attempts remain preserved in
`unknown`, with their reservations consumed. No enrolled-state mutation, Git
commit or push was performed. This is a controlled integration experiment,
not evidence of general autonomy.

The [specification](LIFECYCLE_SPEC.md) separates the three visits, two original
wake-up opportunities, exact acknowledgement and preservation gates. The
[provider terms](TASK_PROVIDER_GRANT.md) require a separately bound grant.
Credentials and consumed historical grants do not authorize a new attempt.

## Implemented scope

- A separate private task ledger with typed append-only transitions, its own
  version/head, stable operation references, conditional writes and sticky pause.
- Exact-projection cognition with one durable grant reservation, send-time
  authority checks, candidate provenance and original-result recovery.
- Three bounded message routes with sender operations, recipient inbox views,
  delivery receipts and independently identified acknowledgements.
- An authored workflow, authenticated guest relay, scoped native workers and a
  maximum-three-visit coordinator. Session remains generic.
- An independent standard-library verifier that reconstructs raw stores,
  requests, responses, transport frames and source bindings.

The supervisor hosts the authored workflow. Each capability dispatch travels
through the authenticated guest relay, which emits the exact RPC and verifies
response bytes. This is not a claim of guest-local autonomous decision making.
A's two deterministic identity workers are not Habitats. Requests and receipts
create no collaboration commitment.

## Verification layers

| Layer | Current evidence |
| --- | --- |
| Portable stores and public Session | Fresh SQLite/file stores; substituted provider and POSIX boundaries where required |
| Actual local shell | Chunked RPC, request tamper refusal, durable cognition reply loss and three-session lifecycle; no KVM identity claim |
| Native identity controls | 17 actual-account worker observations; normal exits, exact A/Core denials, original receipts, acknowledgement and retained safety pause verified |
| Reef execution | The successful frozen run completed three actual B visits and two original claims; three earlier two-visit unknown stops remain preserved |
| Actual provider | One authorized OpenAI response supplied a candidate recovered after an injected lost reply; earlier HTTP 400/401 responses and the DeepSeek transport failure remain separate failed attempts |

The final OpenAI-profile Windows/Python 3.14.7 capability regression discovered
**156 tests: 152 passed, four explicitly skipped, zero failed**. Together with
the unchanged legacy suites' retained checks below, coverage is **202 tests:
194 passed, eight skipped**. These are separate suite executions. The skips
require Linux/root process identity controls and are not permission-isolation
passes. Eleven private terminal-operator controls also passed; they are not
native or provider execution evidence.

| Suite | Passed | Skipped |
| --- | ---: | ---: |
| Capabilities, task backends, workflow, relay, admission and proof controls | 152 | 4 |
| Existing revision store | 9 | 3 |
| Existing revision coordinator | 16 | 0 |
| Existing revision guest protocol | 9 | 0 |
| Existing persistent entry | 3 | 1 |
| Existing private-window ledger | 5 | 0 |

A separately retained local proof runs the actual shell relay for three fresh
sessions, with substituted guest/OS/provider bindings. Its independent auditor
reconstructs completed task history, one substituted provider outcome, two
original consumed windows, the correct comparison result (-1), one result and
the matching acknowledgement. The same package with `--require-live` reports
`incomplete`, with native, Habitat and provider gates pending. This intentional
failure of the live gate is part of verification, not a live execution failure.

The publication verifier also passed: 598 original files retained, 287 Markdown
snapshots and 311 original non-Markdown files. New Python syntax, shell syntax,
portable Markdown links and whitespace checks passed. Raw test output, the local
proof, frozen source and the native-only operator package are retained outside
the repository in the private operator directory; no credentials are included.

Local controls found and corrected a stale-version replay defect: a transition
committed before a crash must be queried under its original memory operation,
rather than resubmitted with the current task version. The control reconstructs
a fresh Session after candidate persistence and verifies continued delivery with
one provider submission. Initial request binding also checks A's original
message operation, not just an equal payload.

The final review also corrected anchored recovery's pause reporting: a native
worker reports `writes_paused` only after a safe owner-bound directory has a
durable pause. An unsafe directory cannot manufacture that diagnostic.

The first actual native attempt, `8849f3ca3ca3407599edf07256a9f1df`, retained a
complete, hash-verified failure package. Its frozen inventory omitted existing
design-directory helpers imported by the legacy Habitat runtime. Initialization
stopped at `ModuleNotFoundError: No module named 'build_initramfs'`, before task
controls, Habitat starts or provider requests. That package is unchanged. The
corrected inventory explicitly includes the five existing runtime helpers; an
isolated-copy import regression covers this dependency boundary without
claiming native behavior on Windows.

The second attempt, `1cc77812173142d1bbaf7ba31b454a0c`, passed runtime admission
and preserved the enrolled and installed inventories. Its capability suite
exposed a test-fixture boundary leak: the historical portable rule fixture's
process-wide UID substitution reached the real scheduler ownership check.
The fixture is now scoped to each rule call, with a regression proving that
other capability backends retain their original identity observations. The
failed suite and unchanged before/after inventories remain in that attempt's
original package. It is not native acceptance of the revised source.

The third native attempt, `49b7e3163a8548dd88c010aa8a34cd24`, captured source
inventory `fc2162afeb3144d174a5862dc7ac2c29c09d9cd8564b984e82bfc23acccda35e`.
Its six suites ran **175 tests: 174 passed, one skipped, zero failed**. The one
skip is an anchored-ledger test that deliberately refuses to model an
unprivileged owner while running as root; the separate native harness exercised
that missing-binding/restored-bytes pause scenario as actual B and passed.

All 17 native worker observations returned normally with the expected UID/GID
and empty supplementary groups. A (`982:982`), B (`981:981`) and Core
(`994:979`) used their actual enrolled accounts. Seven kernel-authenticated
message exchanges agreed with the raw worker output and SQLite receipts.
Original memory lookup, one request/result/acknowledgement, B's recipient read,
foreign-reference denial, explicit private-file read/write denials, missing
evidence and retained pause were observed. Enrolled generation 7, installed
entry and outer boot were unchanged; disposable state was cleaned up.

The sealed package, original failed attempts and complete process output are
retained. This is native process evidence, not three-Habitat or live-provider
evidence. The independent native auditor was subsequently strengthened to
correlate raw wire bytes with worker requests, replies and receipt identities;
that verifier is run offline against the unchanged captured observations. The
updated verifier and reporting text were not re-executed on Reef in that native
attempt. The later positive run below used its own frozen source and fresh grant.

## First live attempt: retained unknown

Run `23836a44980b4b0582f3d26fcdda4533` used the explicitly approved DeepSeek
binding `00e1b3adc2df9d9d2dee6c7047b0daa7b7d86af407227e4099cde985d342d6f1`
and frozen source inventory
`3bffbfae6c357a4e802e1e3b7628ce941fd3c7b745e97c8b777bd5bb2c7b8e93`.
Its immutable package is preserved independently of all subsequent changes.

The independent failure auditor reconstructed 255 sealed members, 26 guest
Session exchanges across all five capabilities, and seven conditional task
events. Two distinct real B boots released normally. Visit 2 consumed the
original wake-up opportunity and queried the original cognition operation;
it did not resubmit. The final independently recovered task version is 7,
in state `unknown`. The provider reservation remains consumed.

The recorded error is `provider_SSLEOFError`. There is no retained TLS-complete,
HTTP-send-enter, HTTP-send-return or provider-response record. The frozen sender
orders TLS completion before HTTP transmission, supporting an inference of
failure before the POST. This is not a provider-side receipt or billing proof.
No candidate existed, so the durable-candidate lost-reply injection did not
occur. There was no result, acknowledgement, completion, third window or third
start. The quiet interval, normal release, enrolled generation-7 history,
installed entry and scoped cleanup checks passed.

The failure audit's verdict is `bounded_unknown_stop_verified`, explicitly with
`positive_lifecycle_pass: false` and `live_provider_pass: false`. Three resealed
tamper controls were rejected. The positive auditor correctly refuses this
two-boot package. An `observations_complete` runtime summary means that the
observations were captured, not that the positive lifecycle passed.

The user subsequently authorized one new OpenAI attempt and a modest ceiling
increase. That attempt used new task, run, provider and bootstrap grant IDs,
the same synthetic projection, and a local USD 0.01 ceiling. It did not reset
or replace any earlier reservation.

## OpenAI attempt: explicit request rejection

Run `f10128d267cf404fb450628b891e348d` used binding
`24ed39b3109f69f72faf2c9958e3cd4963c2fc5d735d998cd3c2412ad126e1a5`
and frozen source inventory
`3114489a4433213a68f2eca40cb90060cd21e2620db61d8004c3ab7144ba72d8`.
Before credential entry, its frozen capability suite ran **155 tests: 154
passed, one skipped**; the actual-account native controls and independent
native auditor passed. An anonymous TLS probe verified connectivity without
sending HTTP bytes or task content.

The authenticated send then produced a retained HTTP 400 response, identifying
`tool_choice` without `tools` as an invalid parameter combination. TLS,
send-enter, send-return, response headers and the raw error body are retained.
No candidate was produced. The original operation was recovered on visit 2,
and the task remained unknown rather than requesting a replacement outcome.
There was no result, acknowledgement or third launch. The source, enrolled
state, installed entry, previous DeepSeek task and both old consumed grant
records were unchanged.

The transferred archive's 485 sealed members were independently checked.
The frozen native auditor passed again offline; the positive lifecycle auditor
correctly failed its three-distinct-boots gate. This request rejection is not
successful model execution and does not validate the lost-candidate-reply path.
The separate failure auditor reconstructed the 260-member lifecycle package,
26 Session exchanges across all five capabilities, seven ledger events, two
normal releases, one original claim, the retained 1,088,000-nanodollar
reservation and quiet/scoped cleanup. Seven doubly resealed tamper controls
were rejected. Its verdict accepts only the bounded unknown stop.
The user reported checking the provider billing and finding no charge for
either attempt. That billing observation is retained separately from raw
provider evidence and does not replenish a call grant.

The corrected request omits both `tools` and `tool_choice`. Its 473 bytes and
new digest are documented in the [provider terms](TASK_PROVIDER_GRANT.md).
Public Session and independent-auditor regressions cover this correction,
including rejection of a resealed request that reintroduces the old field.
The original 494-byte package is unchanged. Another provider submission
requires fresh authorization; it is not triggered automatically by this fix.

## Corrected OpenAI attempt: authentication rejection

Run `26d18fee46eb4bbc92fd107e10dd4bd0` used the corrected 473-byte request,
approved binding
`9744eace8e5a73971ae68b7c154e83256c31609f173417a21b63e9fee1efb435`
and frozen source inventory
`9dd2959b370875d5c2c6df3ad04c373ad9912ff3093e130d943be6b7c56eb6fb`.
Before credential entry, its frozen capability suite ran **156 tests: 155
passed, one skipped**. All 17 actual-account native controls and the independent
native auditor passed, with zero Habitat starts or provider submissions during
those checks.

The initial transport stopped during authentication after upload. A separately
retained resume audit binds the original and resume transcripts, the same
approved manifest, and the byte-identical original bootstrap. The authenticated
resume observed the upload present and all eight guarded deployment, task,
grant, runtime and revocation paths absent before invoking that bootstrap.
It reconstructed one source deployment and one proof transfer. All 511
nonempty combinations of the existing-state guard were denied in its 512-case
local control. This supports the observed recovery of the original unused
operation; it does not claim universal historical non-execution or replenish
authorization. The resume audit is separate from the unchanged original
operator archive.

The provider returned HTTP 401 with code `invalid_api_key` after one observed
TLS-completed POST. The raw response, request identifier and send observations
are retained privately; error text containing masked credential fragments is
not reproduced here. The frozen backend recorded `provider_ValueError` as an
unknown outcome. Visit 2 recovered that original cognition operation without
retry, fallback or replacement submission.

The independent failure auditor verified 485 outer members and 260 lifecycle
members, reconstructing 26 Session exchanges across all five capabilities,
seven conditional ledger events, two distinct B boots, two normal releases and
one original wake-up claim. Independent post-release readback recovered task
version 7 in `unknown`. The one-call reservation, including 4,096 input tokens,
128 output tokens and 1,088,000 nanodollars, remains consumed. No candidate,
lost-candidate-reply injection, result, acknowledgement, completion, third
opportunity or third launch occurred. The enrolled generation-7 history,
installed entry, frozen source, both prior tasks and their consumed grants were
unchanged; quiet observation and scoped cleanup passed.

The failure verdict is `bounded_unknown_stop_verified`; seven doubly resealed
tamper controls were rejected. The native auditor passed again offline, while
the positive auditor correctly rejected the two-boot package. These results
do not accept successful provider execution or the positive lifecycle.
Billing for this third attempt remains unconfirmed: the user's earlier report
of no charge covered only the preceding DeepSeek and HTTP 400 attempts.

The user subsequently directed preparation of a fresh OpenAI attempt with a
new credential. That preparation must preserve all three consumed reservations
and bind a new run to its exact source, projection and finite grant. No further
submission or positive acceptance is implied by that instruction or by this
report.

## Successful OpenAI run: bounded lifecycle completed

Run `0a60b11e298346b49ac01e4e6790b5e2` used approved binding
`393428c004d29a50f3b04dcf366153108e679d499fe27202752753697bfb8ba7`
and frozen source inventory
`2c14d465db34a8215a9df187a098b7fdd83411352576e45e3f52675ce873696a`.
The transferred archive has SHA-256
`642ec1eebfa7eba7026ea775c0a77026b30b2e4e35a977785de06b428e55e41e`.
The extraction audit verified all 495 operator members, including the 270-member
lifecycle package. The frozen independent verifier passed on Reef and again
offline with `--require-live` and the externally supplied approved-binding
digest: functional, Habitat, native identity, provider and sealed-source gates
all passed, with no pending gate and task state `completed`.

Before credential entry, the frozen capability suite ran **156 tests: 155
passed, one skipped, zero failed**. All 17 actual-account native controls and
their independent auditor passed. Those preflight checks started zero Habitats
and submitted zero provider requests. The separate Windows regression remained
**156 tests: 152 passed, four skipped**; substituted tests are not counted as
native or provider evidence.

The successful path reconstructed 51 authenticated B Session exchanges across
all five capabilities, split 19/23/9 across three distinct guest boots:

1. Visit 1 discovered the request, current generation-7 rule and private task;
   recorded the authored `perform` decision and stable effect intents; and
   submitted the approved synthetic projection once. OpenAI returned HTTP 200
   from `gpt-6-luna`, with candidate `{"operation":"compare"}`. The backend
   persisted the candidate before the guest-facing reply was deliberately
   withheld. The task preserved its original cognition operation and an unknown
   observation, checkpointed, registered visit 2 and released normally.
2. Visit 2 consumed the original single-use claim and constructed a fresh
   Session for the new boot. Identity-based recovery and original-operation
   lookup recovered that same candidate without resubmission. After current
   rule, source and authority checks, the bounded executor computed
   `compare(17, 29) = -1`, conditionally persisted it and submitted one result
   under its durable message intent. It registered visit 3 and released
   normally. An actual A-identity worker read and verified the result before
   recording an acknowledgement of that exact task, result operation and digest.
3. Visit 3 consumed the second original claim, recovered B's recipient view,
   verified the acknowledgement and conditionally committed completion.
   Independent B-identity readback after the third normal release recovered
   `completed` at ledger version 16, preserving all 16 events. No further
   opportunity was registered.

The message ledger contains exactly one request, one result and one matching
acknowledgement. The result digest is
`ce695fc8eabd6eeb5b39e8c5f4364bf5b2f36b789c0807710ba432655ca7c078`.
Both consumed wake-up references rejected replay. The calibrated launch evidence
and five-second quiet observation retained exactly three starts and no fourth
start. Raw normal-release and final management observations confirm scoped
runtime cleanup. Generation-7 enrolled history, installed entry, the three
earlier tasks and their consumed grants were unchanged.

The provider reported 63 input and 8 output tokens, 71 total. The local grant
reserved one call, 4,096 input tokens, 128 output tokens and 1,088,000 nanodollars
under its USD 0.01 ceiling. These are authority and accounting observations,
not an independent provider bill or a provider-account spending lock. The
candidate activated no rule, grant or collaboration commitment. A's request and
acknowledgement came from deterministic authenticated workers, not A Habitats
or autonomous model decisions. The authored workflow remained in the supervisor;
each capability request and response passed through the actual guest relay.

This report and the two overview README files were updated after capture.
The archived executed source and raw evidence remain unchanged; no executable
behavior changed in these reporting edits. Acceptance applies to the bound
snapshot above and this controlled three-visit scenario. It establishes neither
general autonomy nor universal exactly-once effects, rollback or authority for
another run.

## Review

**Standards:** the review covered the baseline diff and all new untracked files.
The private store uses a traversable, root-owned outer directory and a B-owned
private inner directory; source remains frozen and publicly readable. Recovery
queries immutable original operations instead of changing their expected
versions. No unresolved confirmed standards violation remains.

**Specification:** no unresolved confirmed implementation defect or scope
expansion remains after review. Raw READY frames, exact worker denials, original
claims, normal release and final Core management observations are independently
checked. The three failed live attempts validate the unknown branch only.
The separately bound successful run satisfies the three-visit/provider gates;
portable tests and earlier attempts are not substituted for that evidence.

## Reproduction and scope boundaries

Run from the project root:

```sh
python -B -m unittest discover -s prototypes/capabilities -t . -v
python -I -B tools/verify_publication.py
```

For a Linux root operator, inspect current enrolled bindings without starting
anything, then run native process controls from an immutable source copy:

```sh
python -B -m prototypes.capabilities.task_live --inspect
python -B -m prototypes.capabilities.task_native --out "$NATIVE_PROOF_DIR"
python -I -B prototypes/capabilities/verify_task_native.py "$NATIVE_PROOF_DIR"
```

`NATIVE_PROOF_DIR` must name a fresh private evidence directory outside the
source tree. The native harness uses actual enrolled A/B/Core accounts, preserves
the current rule and installed entry, and starts zero Habitats/provider calls.
Its verifier reports only native process controls. The prepared terminal entry
requires SSH and sudo authentication because the available public key was
rejected. Passwords are entered only at their respective terminal prompts.

For any separately authorized future live run, use current native inspection to
finish its exact run manifest and obtain a fresh provider grant. The runner rejects missing,
expired or draft authorization before any state provisioning or credential
read. Bind the frozen source, current outer boot, enrolled identities/rule/entry,
images, new stable grant IDs, exact payload and finite validity/retention
instants. Audit the resulting raw package with an independently supplied
`--approved-binding-sha256` and `--require-live`.

Use `verify_task_proof.py` to audit a newly captured package. Substitution cannot
pass the live gate by changing a label. Missing or resealed conflicting evidence
is rejected. Live acceptance requires actual A/Core denials, three trusted
B boots and normal releases, two original consumed windows, one authorized
provider send, matching A acknowledgement, independent completion readback,
unchanged enrolled/installed state and scoped cleanup.

No generic framework, HTTP/MCP service, arbitrary shell capability, unrestricted
key/value store, rule revision, collaboration acceptance or historical-state
migration is included. Automatic retention erasure, host reboot recovery,
universal exactly-once effects and provider-account dollar enforcement are not
claimed. Query authority expires at its concrete bound instant; retained
evidence and failed attempts remain under the operator's scoped custody.
