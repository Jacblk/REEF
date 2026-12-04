# Native execution plan for independent terminal rules

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/NATIVE_TERMINAL_PLAN.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.
> Do not run `prototypes.*` from this tree. Current registry command: `python -B -m reef.members`. The path under development is `python -m reef.brains.agent`.

Status: the separately authorized fresh matrix
`c21ab54edbc647f6a6ecfba1e16eb3ed` **passed both cases and all eight independent
gates per case**. Each used one B start and zero provider requests; normal
release, zero-effect replay, protected-state preservation, and scoped cleanup
were verified. The [results](NATIVE_TERMINAL_RESULTS.md#fresh-native-pair-passed)
record the exact source, bindings, 321-test Linux preflight, and collected proof.
The acceptance contract below remains unchanged.

The first matrix `c05af723d08946b29882f657546f67bb` remains failed/partial. Its
original defer audit failed preservation on the enrolled reply's field shape,
and decline was not started. The narrow correction passed 13 local tests and a
separate read-only audit of the unchanged defer proof. That supplemental result
remains distinct from the new successful execution.

The user explicitly authorized two additional starts for the fresh complete
pair, bringing actual terminal-matrix starts to three overall, with zero
provider requests. The first failed matrix's records and source remain retained.
The successful matrix's disposable source and runtimes were removed after
acceptance; its evidence, state, and grant records remain retained.

## Reviewable packet and execution boundary

Prepare two independent cases: one `defer`, one `decline`. Before requesting
execution approval, provide the operator with the complete frozen source
inventory and archive digest, exact commands, independent rule documents and
digests, synthetic request, current host/boot/BIOS/account/image observations,
fresh run/task/bootstrap IDs, finite validity and retention instants, resource
ceilings, evidence destination, cleanup scope, and expected audit gates.

All command examples in this plan are relative to the frozen project root.
Environment-specific paths and execution identifiers must be supplied through
the reviewed packet, not copied from historical runs. The packet must identify
the current authorization reference and approved-binding digest for each case.
Historical grants and labels supply no authority for this execution.

The pair permits at most two B starts in total: one per case. Each case admits
one bootstrap only, zero provider grants, zero model reservations or calls,
zero wake-up windows or claims, and zero result or acknowledgement messages.
No API key is needed. Failure, an unknown result, or a failed audit stops the
remaining execution; it does not authorize a replacement case or retry.

## Freeze and preflight

Freeze the current verified worktree, including new implementation and tests,
with `task_evidence.source_inventory()` and its required runtime helpers.
Record per-file byte counts and SHA-256 digests plus the aggregate source and
archive digests. Validate archive members before extraction and reject links,
unexpected members, and paths outside a fresh source root. Native source files
must be root-owned regular files with mode `0444`, reached through safe,
traversable parents.

From that frozen project root, run:

```sh
python3 -B -m unittest discover -s prototypes/capabilities -t . -v
python3 -B -m prototypes.capabilities.task_live_terminal --inspect --out "$TERMINAL_INSPECTION"
```

`TERMINAL_INSPECTION` and all `TERMINAL_*` names below are environment-specific
placeholder variables populated from the reviewed operator packet. Output
files must be absent. No variable contains a credential. The inspection command
requires the existing authorized native root context; it is not a local
Windows simulation.

Record actual test counts, skips, and any native-account controls exercised by
the suite. Inspection adds no Habitat start or provider submission; it retains
the enrolled entry's existing safety-pause behavior. A pause is not cleared to
proceed. Recheck the current native binding immediately before admission, not
only when the packet was prepared.

Preflight must establish the installed entry and enrolled generation-7 head,
actual A/B/Core UID/GID bindings and KVM group, source and controller image
hashes, outer boot, resource headroom, and absence of conflicting B execution.
The independent rule/task state must be fresh and disjoint from enrolled state,
historical evidence, source, and the evidence destination. Bootstrap consumption
records remain in a stable namespace so a second process cannot reuse a grant.

Prepare each fresh case without admitting a launch:

```sh
python3 -B -m prototypes.capabilities.task_live_terminal \
  --prepare "$TERMINAL_INSPECTION" --out "$TERMINAL_DRAFT" \
  --choice "$TERMINAL_CHOICE" --run-id "$TERMINAL_RUN_ID" \
  --task-id "$TERMINAL_TASK_ID" --bootstrap-id "$TERMINAL_BOOTSTRAP_ID" \
  --not-before-ns "$TERMINAL_NOT_BEFORE_NS" --expires-ns "$TERMINAL_EXPIRES_NS" \
  --retain-until-ns "$TERMINAL_RETAIN_UNTIL_NS"
```

`TERMINAL_CHOICE` is `defer` for one case and `decline` for the other. Preparation
writes an unauthorized draft and refuses to overwrite an existing file. The
review packet must finalize the current explicit authorization and matching
bootstrap approval reference, then externally pin the exact approved manifest
bytes as `TERMINAL_APPROVED_SHA256`. A draft is not executable authorization.

## Execute each original case once

Create the exact independent rule document and private task binding from the
reviewed manifest. Verify canonical content hashes and run/task/scope binding.
Observe B's native rule read and normal explicit A/Core denials. An unsafe file,
changed rule content, stale reference, or mismatched binding stops admission.

The bounded coordinator checks durable terminal state before creating any request.
On the original fresh case, the actual A worker sends only the non-binding
request. One bootstrap launches the same frozen guest controller. B discovers
capabilities and its task, reads the independent rule, validates the request,
and records the chosen terminal decision through authenticated Session calls.
The supervisor does not supply the choice or the guest's next business call.

After approval, execute only the exact approved binding:

```sh
python3 -B -m prototypes.capabilities.task_live_terminal \
  --binding "$TERMINAL_APPROVED_BINDING" --out "$TERMINAL_PROOF" \
  --state-root "$TERMINAL_STATE_ROOT" --grant-root "$TERMINAL_GRANT_ROOT" \
  --runtime "$TERMINAL_RUNTIME"
```

The supplied root paths are preflighted operator locations; the runtime must
match the runner's fresh per-run runtime name. Source, state, grants, proof and
runtime must be disjoint. Fixed per-case limits are 180 seconds of wall time,
100 seconds per Habitat, one vCPU, 256 MiB guest RAM, a 512 MiB cgroup memory
ceiling, 64 task events, and a five-second quiet observation. The manifest binds
finite validity and retention, with retention at most 24 hours from admission's
`not_before_ns`; this is a retention bound, not an automatic-erasure claim.

Release the original guest normally and record actual process, invocation,
cgroup, management, and guest transport observations. Read the complete task
projection after release. Re-enter the coordinator through fresh identity-worker
Sessions and verify that durable records return the original decision with no
new request, event, reservation, window, bootstrap consumption, guest, result,
or acknowledgement. Preserve before/after records and a bounded quiet
observation. The native execution CLI refuses reused output/state/bootstrap
identities; this replay is not a separate CLI-process recovery execution.

The concrete packet fills the commands' exact paths, IDs, approved digest,
finite validity, and evidence-retention instants.
Neither restarting a process nor re-entering a terminal task renews authority
or extends those bounds.

## Seal and independently audit

Capture raw observations throughout; do not rely on the runner's summary as
acceptance. The proof must include approved bindings, frozen source, canonical
rule content, current admission, native identities and denials, original A
request, authenticated guest frames and Session records, private/task/message
stores, bootstrap and execution observations, terminal readback, durable replay,
normal release, scoped cleanup, and protected-state before/after inventories.

Run the independent native terminal auditor with the approved-binding digest
supplied outside the proof. It must pass the separate source/binding, rule,
functional, native identity, Habitat, zero-effect, replay, release/cleanup, and
preservation requirements in the specification. Retain the original audit
output outside the sealed proof. Substituted fixture tests and historical
local terminal proofs cannot satisfy native acceptance by changing labels.

```sh
python3 -B -m prototypes.capabilities.verify_native_terminal "$TERMINAL_PROOF" \
  --expected-binding-sha256 "$TERMINAL_APPROVED_SHA256"
```

The audit command is read-only and takes no credential. Keep its output outside
the sealed proof and compare every gate, rather than accepting a runner summary.

Retain every failed attempt and its observations. Do not alter source, rule,
approved binding, or sealed evidence to convert an existing execution into a
pass. Any corrected implementation needs a fresh reviewable execution scope.

## Credentials, retention, and cleanup

If remote privileged access is needed, use the existing authenticated channel
and a masked local credential handoff. Keep credentials out of arguments,
logs, proof files, and Git, and remove task-created handoff material after use.
This terminal profile never requests or reads a provider API key.

Stop only the current case's named processes or units. Verify original PIDs,
invocations, cgroups, and runtime absence before removing disposable runtime
or source paths. Preserve task/rule/bootstrap records, sealed proof, test and
operator outputs, and all earlier evidence. An abnormal stop or uncertain
cleanup remains explicit and cannot satisfy normal-release acceptance.

Use operator-selected retention destinations. A recorded retention deadline
does not establish automatic erasure. This plan adds no permanent host
configuration change, installed-entry publication, rule revision, connector
loss recovery, or host-loss recovery.
