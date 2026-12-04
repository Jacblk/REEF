# Live validation of the controller and recovery repairs

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/REVIEW_REPAIR_LIVE_RESULTS.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.
> Do not run `prototypes.*` from this tree. Current registry command: `python -B -m reef.members`. The path under development is `python -m reef.brains.agent`.

**Status: native preflight, one new bounded recovery run, and both independent
audits passed.** This closes the live checks in the
[repair validation plan](REVIEW_REPAIR_LIVE_PLAN.md) for the implementation in
[the repair report](REVIEW_REPAIR_RESULTS.md). No Git commit or push was performed
during that validation.

The operator ran on 2026-11-28 from 08:56:31 to 08:59:30 America/New_York
(EST, UTC-05:00), converted from the retained original Unix timestamps.
The live driver ran once.

## Execution and source binding

The executed source was the uncommitted repair worktree based on
`543040061ada4df310691155a29c3c5bf862a1be`, frozen before native testing. Its
archive contains 200 regular files, including the required runtime helpers.
Post-run documentation updates are outside that frozen source digest.
The original archive, inventory, operator, and audit outputs are retained.

| Binding | Observed value |
| --- | --- |
| Current authorization | `repair-live-validation-2026-11-28` |
| Run | `d0a44b7d3de74261966ab701de3de44a` |
| Task | `31fda4057c804fcda58a1460b54c69fd` |
| Bootstrap grant | `c90ec13ce09f4188ab8eeda0f1aebc7d` |
| Provider grant | `35998c6b09c444c6af1156adc7711a39` |
| Outer boot | `d0338f86-92ae-4ac6-91cd-a386d9877338` |
| Source inventory SHA-256 | `eb3b76d7e90b4e9bf25f9153202fad5f6ecf91f27f8a680e780a47361f4089cd` |
| Source archive SHA-256 | `9174487fbd8acfbea936ea4c9d0c00e343013825895937eb57692a9a6cb9cef9` |
| Source manifest SHA-256 | `996e997a07299b346771608c1103dc75710d44684491b25a4ab8ef40df05df91` |
| Operator SHA-256 | `2132b3f533f82d6afe960985e6e0707164521c6016849595aa6896726b16f41c` |

The historical CLI compatibility label remains
`user-authorized-ssh-model-recovery-2026-11-25`; the separate authorization record
binds the current request, fresh IDs, source hashes, and limits. No historical
grant was reused.

## Native preflight

The complete capability suite ran as Linux root from the frozen project root:

```sh
python3 -B -m unittest discover -s prototypes/capabilities -t . -v
python3 -B -m prototypes.capabilities.task_live --inspect
```

The suite ran **255 tests in 126.528 seconds: 254 passed, one skipped, zero
failures or errors**. The skipped test was
`test_anchored_missing_binding_retains_pause_after_restoration`, whose anchor
contract requires an unprivileged caller; it passed in the earlier Windows
suite. The four Linux-root UID/GID controls and the POSIX worker identity control
that Windows skipped passed in this native suite.

Inspection confirmed the current boot and BIOS, A UID/GID 982/982, B 981/981,
core 994/979, KVM group 992, the generation-7 head, expected bounded rule,
installed-entry and enrolled-state inventories, and image/source bindings.
Inspection recorded zero guest starts and zero provider submissions. Existing
entry safety behavior and persistent history were preserved.

## New integrated recovery run

The repaired source completed the ten original fault gates, a recovered
supervisor, and terminal replay under the original run/task/operation bindings.

| Observation | Actual count |
| --- | ---: |
| Supervisor processes | 12 |
| External supervisor kills | 10 |
| Real B Habitat starts | 3 |
| Original single-use claims | 2 |
| Provider submissions | 1 |
| Request, result, and exact ACK messages | 3 |
| Private task records | 16 |

The single OpenAI `gpt-6-luna` response selected `compare`. The bounded guest
calculation returned `-1` for `[17,29]`; the provider response, guest observation,
private candidate/result, delivered result, and exact ACK passed the repaired
association check. Provider usage was 63 input tokens and 8 output tokens,
71 total. The USD 0.01 local reservation is not a measured invoice amount or a
provider-side spending cap.

All three guests were released. Recovery reused the original opportunities and
receipts; terminal replay added no guest start, provider send, claim, or message.

The independent recovery audit ran on the original Reef boot while the original
connector was alive. It returned `pass`, scope `native-habitat-live-provider`,
task state `completed`, no errors, and no pending checks. All nine gates were
true: `functional`, `guest_reconciliation`, `habitat`, `native`,
`original_operations`, `provider`, `real_supervisor_restarts`,
`resource_ceilings`, and `sealed_source`.

## Historical controller proof re-audit

The retained original proof for controller run
`995431ea4d4ba1b53642c99876bf872e` was checked read-only by the repaired controller
auditor with `--require-live` and the original approved binding digest
`1ea6f24bca9c99f48982f6199ee3d4d637d006c40798b9e7d64640ad31df7e87`.

It exited zero and returned `pass`, scope `live`, task state `completed`, no
errors or pending checks, and all five gates true: `functional`, `habitat`,
`native`, `provider`, and `sealed_source`. This exercises the repaired full
readback verifier against historical executable evidence. It is not a new
controller execution or an additional provider call.

## Evidence and cleanup

The downloaded `review-export.tar.gz` contains 1,355,788 bytes and has SHA-256
`5f298031c6a7c686f0fbd693898fc13afd078ae34caba07ff22f4452416b5e23`.
Its length and digest matched the remote result before extraction. Archive
inspection rejected unsafe paths, links, duplicate names, and type/case
collisions. Evidence is retained outside Git; use an operator-selected
`<evidence-root>` for the following relative paths:

| Evidence | Path relative to `<evidence-root>` |
| --- | --- |
| Final operator result and progress | `operator-result.json`, `progress.jsonl` |
| Original export and collection inventory | `review-export.tar.gz`, `collection.json` |
| Native suite output | `export/operator/14-capabilities-suite.stderr` |
| Native inspection | `export/operator/native-preflight.json` |
| Original-boot live audit | `export/operator/17-live-audit.stdout` |
| Historical controller audit | `export/operator/18-historical-controller-audit.stdout` |
| Sealed recovery proof | `export/proof/` |
| Original frozen source and manifest | `local/source.tar.gz`, `local/source-manifest.json` |
| Operator and credential-safe relay | `local/live_operator.py`, `local/relay_live.py`, `local/relay.log` |
| Subsequent SSH/upload cleanup confirmation | `remote-cleanup.stdout` |

After acceptance, the operator verified all three guest units were gone,
stopped the connector, checked all twelve supervisors had no active process,
and removed only the scoped runtime/source and uploaded archive. The root-owned
temporary provider credential was deleted. The original run, grants, sealed
proof, and root operator reports remain on Reef.

After the verified download, separate cleanup rechecked all thirteen scoped
services were inactive and the credential/runtime/source paths were absent.
It removed the five remaining upload files and the unique temporary SSH public
key entry, preserving every other authorized-key byte. The local encrypted
credential handoff was deleted after receipt; the task's local private key and
public-key file were deleted after evidence retrieval. Remaining non-secret
local temporary scripts, logs, status files, and archive copies could not be
deleted: automatic approval review rejected the scoped batch cleanup with
`blocked by policy` and no further reason. They are outside the repository;
the durable evidence copies remain intact. That validation made no password
or sudo-policy changes and created no permanent SSH alias.

Independent artifact and documentation reviews found no actionable issues.
Publication verification preserved all 598 protected original files and checked
394 current Markdown files with 6,772 resolved link targets. The final diff
check passed. No executable source changed after the frozen native run.

## Scope limits

This establishes the repaired bounded recovery chain on one observed outer
boot, including native identities, real Habitat execution, and one provider
call. Negative regressions remain the local/native controls in the repair
report; not every negative case was injected into a real Habitat. This live run
used `perform` and `compare`; it does not establish new live `sum`, `defer`, or
`decline` coverage. Host reboot recovery, connector-loss recovery, and automatic
retention expiry were not tested. The successful native audit is retained
evidence from before connector cleanup; an offline re-read after cleanup is
not a new native audit.
