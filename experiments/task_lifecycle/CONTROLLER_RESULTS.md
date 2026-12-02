# Habitat-local bounded controller: verification status

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/CONTROLLER_RESULTS.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.

> Subsequent review repairs: see [the repair report](REVIEW_REPAIR_RESULTS.md)
> for current implementation and local verification status. The observations
> below retain the original frozen-run scope and are not a live acceptance of
> the repaired source or auditors.

**Status: the local substituted milestone and one frozen three-visit live run
passed.** The live run also passed native identity, real Habitat, real provider,
functional, and sealed-source gates. No second Habitat or provider attempt was
made after that run. Historical grants and environment identifiers were not used
as current bindings. No Git commit or push was performed.

The [acceptance specification](CONTROLLER_SPEC.md) defines the branch, recovery,
evidence, and preservation gates. Baseline was commit
`23a75c960711ea7ac03c16ec04058fa67c89ac33` on `main` tracking `origin/main`,
with an initially clean index and working tree.

## Implemented behavior

- The finite controller in [task_guest.sh](task_guest.sh) originates each
  `Session.describe/execute/lookup` request after the authenticated boot binding.
  It discovers the task through B's authenticated memory context, reads the
  current rule and non-binding request, and selects its next call from a finite
  persistent operation catalogue. Model text is only a validated data candidate.
- [task_live.py](task_live.py) no longer constructs `TaskWorkflow` or supplies a
  business decision for a new run. `GuestSession.run_controller` validates and
  dispatches guest-origin requests; the supervisor retains authority, resource,
  launch, effect, and release responsibilities. The legacy workflow remains only
  in historical regression controls.
- Fresh file-backed generation-1 rules select `defer` and `decline` in isolated
  tests. The enrolled generation-7 entry remains the live `perform` binding and
  is read-only. Its R2 optional-review rule is not represented as a unique or
  general decision algorithm.
- Persisted decisions carry exact task, request, fixture, and rule references.
  Fresh boots recover those references, durable intents, original effect
  operations, checkpoints, and terminal decisions. `Session` has no task-specific
  route.
- Defer and decline create no cognition call, result, wake-up, or subsequent
  start. The positive path retains three starts, two original single-use
  opportunities, and one provider submission as ceilings.
- The live manifest now binds the controller source hash to the image init hash
  and frozen source. Unknown, missing/conflicting ACK, illegal candidates,
  revocation, operation conflicts, and missing evidence do not report completion.
  Missing private evidence retains the sticky safety pause.

## Verification performed

The final Windows/Python 3.14.7 capability run used:

```sh
python -B -m unittest discover -s prototypes/capabilities -t . -v
```

It discovered **195 tests: 191 passed, four explicitly skipped, zero failed**.
The four skips require Linux/root process identity controls and are not counted
as native passes. This total includes the legacy regression suites; it is not a
sum of separate native or live runs.

| Included control | Result | Evidence level |
| --- | --- | --- |
| Ten guest controller behavior tests | Passed | Actual local Bash processes, fresh file/SQLite stores, substituted provider and POSIX boundaries |
| Twenty-eight independent controller-proof tests | Passed | Raw sealed local captures and tamper controls; no runtime import in the verifier |
| Live admission and image-binding tests | Passed | Manifest validation only; zero Habitat starts or provider submissions |
| Native identity admission regressions | Passed, with documented skips | Portable controls only; no new actual-account observations |
| Legacy supervisor lifecycle and adapters | Passed | Historical behavior retained for regression, not accepted as controller-origin evidence |

The controller scenarios covered `perform`, `defer`, and `decline` through the
same guest code, discovery as every boot's first business request, original-rule
preservation, three-visit completion, missing and conflicting ACK, revocation,
illegal candidates, terminal replay, sticky pause across boots, and lost
cognition, memory-candidate, and result-message replies. The positive controls
observed one substituted provider call and two original windows; terminal
branches observed zero of each. Missing ACK persisted bounded `unknown` with its
reason rather than completing.

The independent [controller proof verifier](../../verification/task_lifecycle/verify_controller_proof.py) audited
fresh local perform/defer/decline packages. It accepted only the substituted
sealed-source and functional gates; `require_live` returned `incomplete` with
native, Habitat, and provider pending. Tamper controls rejected driver-RPC echo,
host-preconstructed request summaries, changed controller bytes, changed decision
basis or authorized history, added terminal effects, changed preservation,
missing or additional conflicting original lookups, missing challenges, and
manifest relabeling. The verifier reconstructs raw READY/CHALLENGE/BIND and
guest requests and backend observations independently rather than trusting a
supervisor outcome. It accepts committed memory/result replies recovered only by
their original lookup and rejects duplicate or conflicting recovery evidence.

`bash -n prototypes/capabilities/task_guest.sh` and `git diff --check` passed.
The publication verifier also passed: 598 original files, 287 original Markdown
snapshots, 311 original non-Markdown files, and 6,076 links across 379 current
Markdown files checked with no failures. Local proof directories and test stores were
created under temporary directories and cleaned; no raw proof or credential was
added to the repository.

## Frozen live run: bounded controller completed

Run `995431ea4d4ba1b53642c99876bf872e`, task
`f7597015e5c2b1504ab369a632b44719`, used approved binding SHA-256
`1ea6f24bca9c99f48982f6199ee3d4d637d006c40798b9e7d64640ad31df7e87`.
The executed source inventory contains 186 files with SHA-256
`7924a126c9eb0c230084b75d10bac7f636a3b442d0ff46e6871f90a052ca71e8`.
The controller source SHA-256 is
`b0dc41265be7338d65b9f2e3f093c29fb239e4bfa55cc977199af0b211e98e9e`,
and the executed initramfs SHA-256 is
`b99b85e7ed3efd7dc9503151bd7f1d303a81a6d33906c1d9ddbb0766abcbb109`.

- The frozen native suite ran 190 tests: 189 passed, one documented skip, zero
  failed. All 17 actual-account controls completed with normal worker exits and
  the expected A/B/Core identities. Those controls started zero Habitats and
  submitted zero provider requests.
- Three distinct actual KVM B boots consumed one bootstrap and two original
  single-use opportunities. The controller originated its business requests in
  the guest. A fourth start did not occur, and all three releases and scoped
  runtime cleanup passed.
- One authorized OpenAI `gpt-6-luna` response supplied `{"operation":"sum"}`.
  The provider reported 63 input, 8 output, and 71 total tokens. B computed
  `sum(17,29) = 46`, delivered exactly one result, and completed only after A's
  exact acknowledgement. The final private ledger is `completed` at version 16.
- The independent verifier currently reports `status: pass`, `scope: live`, with
  sealed-source, functional, native, Habitat, and provider gates all true. Its
  first audit rejected `Bounded A worker observations differ`: native A calls
  were present in `message-transport.jsonl` and `workers.jsonl`, not in
  `events.jsonl`. The verifier was corrected to reconstruct those raw calls,
  their actual UID/GID/groups/PID bindings, and their exact receipts. The
  lifecycle was not rerun and no additional provider call was made. The audit
  also requires one continuous A Session context, one PID for result reading and
  acknowledgement, and the expected visit timing; mixed `guest_boot` contexts,
  split workers, late acknowledgement and file-only evidence are rejected.
- Enrolled generation-7 history, installed entry, previous failed and successful
  task records, and consumed grants were unchanged. Quiet observation, original
  wake-up replay denial, normal release, and scoped cleanup all passed.

The retained operator archive is `live-operator-proof.zip`, 2,198,655 bytes,
SHA-256 `f4984f99fed318c0e13075303109cc79d41285f7b2b607c58d56f34b6584313a`.
Raw evidence remains outside the repository. The archive binds the actual source,
image, accounts, operation references, guest frames, provider exchange, releases,
and preservation inventories described above.

## Remaining scope and limits

- The pinned Habitat BusyBox executed the frozen controller successfully. The
  local shell remains Bash; portable tests do not independently reproduce the
  native or KVM environment.
- The 17 frozen native controls established actual-account isolation, explicit
  foreign denials, original receipts and scoped cleanup. They did not exercise
  guest-origin decisions and are not a Habitat substitute.
- The frozen KVM run established its three authenticated boots, original
  single-use claims, quiet observation, normal releases and scoped cleanup.
  Supervisor-process recovery and host reboot/loss recovery were not exercised.
- One authorized provider exchange occurred in the frozen run. The provider call
  in portable tests remains substituted and is not additional provider evidence.
- The finite rule interpreter and fixed `[17,29]` task do not establish general
  autonomy, a general planner, arbitrary shell, unlimited storage, multi-Agent
  collaboration, universal exactly-once effects, or self-modification. The
  verifier runs offline against retained evidence; its later corrections do not
  change the frozen executable or claim a second live observation.

## Future acceptance preparation, not authorization

The completed frozen run does not authorize another deployment, Habitat start or
provider request. A future run needs fresh approval for its exact source and
environment, including current accounts, enrolled state, image hashes and
runtime paths. A new manifest must bind new run/task/bootstrap/provider-grant IDs
to the exact controller/image source hashes. No historical report is a current
environment substitute.

The executed synthetic data was limited to `measurements: [17,29]` and
`allowed_operations: ["compare","sum"]`, with candidates `{"operation":"compare"}`
or `{"operation":"sum"}`. Its ceilings were three B starts, one bootstrap, two
original windows, one provider submission, one request/result/ACK each, 360
seconds overall, 100 seconds per visit, one vCPU, 256 MiB guest RAM with a 512
MiB cgroup ceiling, 64 task events, 2 KiB messages, and 24 hours retained
experiment state. The provider reservation was one call, 4,096 input tokens,
128 output tokens, and at most USD 0.01 under the OpenAI profile. These observed
limits do not extend to another run.

The retained operator package preserves raw challenge/BIND/request/response
frames, source and image hashes, account identities, original operation receipts,
reservations, starts/releases, enrolled and installed before/after inventories,
quiet observations, and scoped cleanup. The independent controller verifier
passes with `--require-live` and the externally supplied approved-binding digest.
Any future failure or uncertainty must be retained, not repaired by another
submission.

## Reproduction

Run from the project root:

```sh
python -B -m unittest discover -s prototypes/capabilities -t . -v
python -I -B tools/verify_publication.py
bash -n prototypes/capabilities/task_guest.sh
```

The frozen native/live commands and raw proof remain in the external operator
package, not as a request to execute them again. Any new native or live command
requires a separate current binding and approval as described above.
