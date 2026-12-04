# Live validation of the controller and recovery review repairs

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/REVIEW_REPAIR_LIVE_PLAN.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.
> Do not run `prototypes.*` from this tree. Current registry command: `python -B -m reef.members`. The path under development is `python -m reef.brains.agent`.

**Status: completed; native preflight and the bounded live run passed.** See
[the observed results](REVIEW_REPAIR_LIVE_RESULTS.md) for counts, independent
audits, evidence, and cleanup. The plan below records the authorized scope of
the new run; no old grant was continued.

The scope follows the existing [recovery run plan](LIVE_RECOVERY_PLAN.md),
[recovery specification](RECOVERY_SPEC.md), and
[repair report](REVIEW_REPAIR_RESULTS.md). It adds no Git commit or push and
does not alter the installed entry, enrolled generation-7 history, permanent
SSH configuration or sudo policy.

## Current authorization and fresh identity

The user authorized supplementing live validation and chose to enter the
provider key in a separate local window. The current authorization reference
is `repair-live-validation-2026-11-28`. All new effects use these fresh IDs:

| Binding | Value |
| --- | --- |
| Run | `d0a44b7d3de74261966ab701de3de44a` |
| Task | `31fda4057c804fcda58a1460b54c69fd` |
| Bootstrap grant | `c90ec13ce09f4188ab8eeda0f1aebc7d` |
| Provider grant | `35998c6b09c444c6af1156adc7711a39` |

Authenticated SSH observed hostname `reef-core-01` and outer boot
`d0338f86-92ae-4ac6-91cd-a386d9877338`. The host key matched the retained public
fingerprint. Root preflight must independently recheck this boot, BIOS, accounts,
entry, rule/head, images, source, KVM and absence of conflicting execution.
Historical identity observations are expectations to check, not current facts.

The existing driver and generated manifests retain the literal compatibility
label `user-authorized-ssh-model-recovery-2026-11-25`. That label does not grant
authority for this run. A separate operator authorization record binds the
current user request, fresh IDs, source/archive digests and limits to this run;
the compatibility label is explicitly identified there as historical.

## Frozen source and native preflight

Freeze the current worktree, including uncommitted repairs and their tests.
Use `task_evidence.source_inventory()` and its five required runtime helper
files, not `git archive HEAD`. A separate `source-manifest.json` records every
member, the aggregate source digest and the archive digest. Its own expected
digest is supplied independently to the operator. Before extraction, reject
links, unexpected members and paths outside the fresh source root. All frozen
source files must be root-owned regular files with mode `0444`.

From that frozen project root, run the complete capability suite as Linux root
before provisioning any live run or grant:

```sh
python3 -B -m unittest discover -s prototypes/capabilities -t . -v
python3 -B -m prototypes.capabilities.task_live --inspect
```

The unit suite uses temporary fixtures and substituted providers; its native
endpoint controls use actual UID/GID workers. Record actual counts and skips.
Inspection starts no guest and sends no provider request, but retains the
existing entry's safety-pause behavior. Never clear a safety pause to proceed.
Any failed applicable check stops before the live driver.

## One bounded live chain

Use the original ten fault gates, recovered supervisor and terminal replay:
at most twelve supervisor processes, ten external kills, three real B starts,
one bootstrap, two original single-use claims and one provider submission.
Run the automatic driver only once; it provisions fresh state immediately
before execution. A failed or uncertain send never authorizes another call or
replacement run.

The synthetic projection is unchanged: measurements `[17,29]`, with only
`compare` or `sum`. The existing OpenAI `gpt-6-luna` profile permits one text-only
request, no tools or streaming, 4,096 reserved input tokens, 128 output tokens,
35 seconds, a 16,384-byte response limit and a USD 0.01 local reservation.
This is not a provider-side spending cap. Existing 360-second run validity,
100-second visits, memory/CPU limits and 24-hour record retention remain intact.

The independent repaired live auditor must pass on Reef, in the observed outer
boot, while the original connector remains alive. Record all gates and actual
counts. Write operator logs and audit outputs outside the sealed proof directory.
Preserve every failure and never replace source, binding or evidence to make an
existing run pass.

## Controller proof re-audit

The recovery proof does not exercise the separate controller readback auditor.
If the original controller proof is retained, re-audit it read-only with the
repaired controller verifier and its original approved-binding digest
`1ea6f24bca9c99f48982f6199ee3d4d637d006c40798b9e7d64640ad31df7e87`.
For the archived operator ZIP, first check the original archive digest recorded
in [controller results](CONTROLLER_RESULTS.md). Do not change the proof format
or binding. This tests the new auditor against historical executable evidence;
it does not claim a second controller execution or buy another provider call.
If the proof is unavailable, report that limitation explicitly.

## Credentials, artifacts and cleanup

The user enters credentials manually in a masked, paste-capable local window.
The local temporary handoff is encrypted with the current Windows account;
credentials are never included in command arguments, chat, source or logs.
The provider key is sent over authenticated SSH and written only to a root-owned
`0600` temporary file when needed. Delete the local encrypted handoff after
consumption and the remote provider credential in final cleanup, including on
failure. No permanent password or sudo-policy change is required.

Retain the sealed proof, original run/grant records and operator/audit reports.
After a successful live audit and verified guest release, stop only this run's
connector and clear only its exact test units and disposable runtime/source
files. Remove this task's temporary SSH public-key entry and local private key
after evidence retrieval. Unresolved execution keeps its evidence and is not
reported as normal release. Environment-specific artifact locations are operator
bindings, kept outside portable project documentation and version control.
