# Controller and supervisor recovery review repairs

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/REVIEW_REPAIR_RESULTS.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.

**Status: repairs, local verification, and the separately bounded live
validation passed.**

Subsequent live validation followed the
[separate repair validation plan](REVIEW_REPAIR_LIVE_PLAN.md). The
[live results](REVIEW_REPAIR_LIVE_RESULTS.md) record Linux-native tests, one new
recovery run, and a read-only historical controller proof re-audit. The
observations below describe the earlier local repair phase.

This repair follows the six findings reviewed against commit
`543040061ada4df310691155a29c3c5bf862a1be`. The starting `main` worktree and index
were clean, with no commits ahead of the recorded `origin/main`.

The scope is the existing bounded controller, same-outer-boot supervisor
recovery, and independent evidence verification. The accepted public seams
remain the supervisor process, Session operations, and raw-proof auditors in
the [controller specification](CONTROLLER_SPEC.md) and
[recovery specification](RECOVERY_SPEC.md).

## Findings and implemented behavior

| Finding | Repair and regression |
| --- | --- |
| Pending requests could dispatch before recovering the active guest's identity and control | A mismatched or uncontrolled guest must not cause a new effect. Check the complete original guest binding before resuming or dispatching pending requests. |
| Revocation during the wait for a wake-up window could still consume its claim | Recheck current authority after waiting and before consuming the original opportunity; the revoked path must leave the window unclaimed. |
| The recovery A worker could acknowledge an incorrect arithmetic result | Verify the original task, fixture, result operation, digest and bounded arithmetic before issuing the exact acknowledgement. |
| A terminal readback could contradict the task identity or reconstructed content | Independently reconstruct the full task projection from its binding and raw history, and compare the whole readback. |
| The native preservation gate trusted a `preserved` flag without comparing original observations | Compare the actual before/after values for every protected field as well as validating the report. |
| Provider evidence and the adopted candidate could each be internally consistent while disagreeing with each other | Bind the provider outcome, guest-visible original cognition response, persisted candidate, delivered result and exact ACK into one evidence chain. |

## Verification

The six reviewed defects were reproduced before their fixes:

- Three runtime regressions failed as expected: an unmatched guest caused one
  provider submission, revocation during the due-time wait consumed one claim,
  and a self-consistent incorrect result received an ACK.
- Proof regressions produced 17 expected failures: 12 contradictory terminal
  readback variants, one provider/private-candidate disagreement, and four
  changed native inventories that a `preserved` flag incorrectly admitted.
  The unchanged native inventory control passed.
- Cross-review also reproduced a missing final association: a delivered result
  and ACK could be self-consistent but disagree with the private result. That
  complete-proof control failed before the shared verification was extended.

After repair, all nine targeted test methods passed. These include the normal
ACK replay control, which still sends only once. The readback regression now
covers 16 variants, including JSON type changes; native preservation covers five
changed-value variants plus an unchanged positive control. Both recovery audit
entry points use the same independent candidate/result/delivery/ACK check. It
retains valid partial states where the actual ACK exists but the private ACK
record has not yet been written.

The complete capability suite ran **255 tests in 436.176 seconds: 250 passed,
five skipped, zero failures or errors**. Four skipped controls require Linux
root and actual unprivileged UID/GID workers; one requires POSIX worker identity.
The Windows run does not establish those native gates. All changed Python files
(nine) also passed syntax compilation without creating bytecode files.

Reproduction commands, from the project root:

```sh
python -B -m unittest discover -s prototypes/capabilities -t . -v
python -I -B tools/verify_publication.py
git diff --check
```

Publication verification passed: all 598 protected original files were preserved,
392 current Markdown files were checked, and all 6,763 Markdown link targets
resolved. The final diff check passed. Separate standards and specification
reviews found no actionable issues. Temporary test fixtures were cleaned up;
the repair leaves only its source, regression tests and documentation changes.
No changes were staged, committed or pushed during the local repair phase.

The process regressions use actual local supervisor and shell processes.
Provider and platform boundaries are substituted where needed; the native
preservation controls substitute BIOS and proc observations explicitly. These
tests do not establish native Linux account, KVM/Habitat or live-provider
acceptance.

## Historical evidence and limits

The [controller results](CONTROLLER_RESULTS.md) and
[recovery results](RECOVERY_RESULTS.md) retain their original frozen-run
observations, earlier failures, source bindings and evidence locations. These
repairs do not establish that an original live run experienced the reviewed
faults. The later historical controller re-audit is reported separately; it does
not retroactively extend the original run's execution scope.

The completed local repair phase performed no SSH deployment, new Habitat
execution or real-provider submission. The repaired live code paths and
strengthened native audit gates subsequently passed the separately recorded live
verification. Historical proof availability and any requirement for the original
outer boot and surviving connector remain applicable; the old recovery proof
was not revalidated against a new boot.
