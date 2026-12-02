# Corrected-import isolated H40 return acceptance

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/g4_cognition/RETURN_IMPORT_RETRY_BINDINGS.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../../docs/development.md) for the active layout.

This is a fresh attempt within the authorized H40 repair and complete-flow task after repair commit `a9a93ba9fad66a83e2a544b780f3936e8982e1e7`. It tests the complete normal Habitat path on a private H38 copy. The real enrolled B remains at generation 6. Historical attempts and evidence are retained unchanged.

## Bindings before the first launch

| Item | Bound value or required evidence |
| --- | --- |
| Run | `170eb34b15ab4f6b8161a864c5df6fbf` |
| Fresh ordinary invitation | `a855ab3e772a471ca68ae6f38ecb4a28` |
| Reef boot | `d4c09c50-0990-4a92-893a-f774f3d91a23`; recheck immediately before admission |
| Identity | Retained Windows host and VMX identity, live pinned SSH key, and root-readable guest BIOS UUID all matched in the read-only preflight. No endpoint or credential is embedded in this document. |
| Operator | `reef-admin`, using the explicitly authorized sudo session for bounded preparation, tests and this run |
| Restricted principals | B: UID/GID 981/981; A: 982/982; Core: 994/979; preference service: 995/980. Each has its own primary group, no supplementary groups and a nologin shell. |
| Real B anchor | Generation 6; edition `5f5e50637f03e2a73a89c2387919e474c7d2b94cb3620beae2ee995959abecbc`; head-file bytes `9a53e401434be5cfab7804ea741ab8618b41dcd5c867d2661df8db0559fe5b48` |
| Private trial anchor | H38 generation 4, edition `5f22e61da2aa60406a570c50d919bcad5968150759cc1d13a45c532479df2f39`; archived head-file bytes `01b742f21d6a67b919e9a5fc40c3238559d57938e8bfe44cfccd2a59cf3d238a` |
| Isolation | Copy B and its installed entry into fresh directories with distinct inodes and preserved ownership/modes. Restore only the copy's authenticated generation-4 head and remove only its copied return subtree. Bind both copies inside a private mount namespace; prove the namespace and mounts differ from PID 1. Compare the real B and entry trees before and after. |
| Code and terms | Freeze the new operator, wrapper, verifier, all dependencies and these terms. The source archive SHA-256 and every member digest must be recorded before a grant. The archived `accepted-design.md` is an exact copy of these terms. Source is root-owned and read-only, with 0755 code directories and 0444 files so bounded A/Core scripts can discover their imported modules. Private state and evidence remain restricted. |
| Kernel / stock initramfs / QEMU | `0ad39b13e289e1a5cf806d14541ac8f221eefe849017f5915e0846917ed67785` / `1ae1dbcacde22adeab2ec3505675cf4b1ee9b1f980cec7955dc83f21940f63c0` / `fa552a45c337a88fe71e1e1af9ebace875f30e88685a6986d9406c92efaf44cb` |
| Resources | At most one B Habitat at a time and three scored starts total. Each: 1 vCPU, 256 MiB guest RAM, 512 MiB cgroup maximum, zero swap, 32 tasks, the existing CPU quota, no guest NIC and 100-second runtime maximum. Admission requires at least 1.5 GiB available memory and 100 MiB free at each bounded evidence/runtime/state location. |
| Stop authority | Only the fresh bootstrap unit and scheduled units belonging to this run, current Reef boot and B UID. Check transient unit identity and invocation before stopping. Never stop another trial, the Reef outer VM, the gateway or a desktop VM. |
| Preference | Existing preference service active; an authenticated Core evaluation from the bound service peer returns only `allow: true`. Do not change B's preference for this run. |
| Pending execution | No current QEMU, B executor, B KVM descriptor or occupied run path may exist at admission. |

## Required sequence

1. First reproduce the original import failure under A/Core against the untouched 0711 source and require the same files to import under A/Core from the new 0755 source. Run the relevant regression modules as the authorized root provisioner in a separate bounded test scratch. Include the eight formerly skipped ownership/service-identity cases, the new wrapper and verifier controls, and the repaired guest protocol. Stop before any Habitat if a required check fails. Before any grant, require a separate restricted Inbox start/stop check with no submission, evaluation or private-state access, and retain its raw log. Then test the frozen guest shell under B's actual unprivileged identity with the stock BusyBox.
2. Visit 1 uses one operator bootstrap with an immutable expiry/identity binding and exclusive durable consumption. B opens by identity only, reads retained history and explicitly adopts the bounded authored rule. One publication advances the isolated head from 4 to 5; original-operation query and identical retry return the same receipt. B registers exactly two single-use opportunities before any invitation: delays 90 and 200 seconds, each with a 45-second claim interval. B releases normally.
3. While B is stopped, A submits the fresh ordinary synthetic invitation and retries identically. Observe one queued unanswered row, the same queue receipt, unchanged private head, zero commitment, and no Habitat start caused by delivery.
4. Visit 2 uses B's first due opportunity. The same frozen image discovers the invitation through the normal private entry, recomputes its terms and chooses the bounded rule's deferral. One publication advances 5 to 6. Query and identical retry return the original receipt, including the exact saved reason. The queue remains unanswered, and B releases normally.
5. Visit 3 uses B's second due opportunity. The same image opens by identity only and queries the original deferral operation. B itself compares the persistent reason, receipt reason and bound rule, along with the invitation, terms and rule version. It rereads historical work and releases without saving or registering another opportunity. Generation stays 6.
6. Replay both consumed operations against the retained ledger and observe no claim. Continue the independent execution observer for at least 25 seconds without another start. Capture the final ledger, inbox, private state, permissions, management state, source hashes and calibrated gateway readings before sealing.

## Pass criteria and failure handling

The new wrapper and independent verifier must both pass. Require exactly three authenticated KVM executions of one frozen image, the generation sequence `4 -> 5 -> 6 -> 6`, two unique private publications with idempotent original-operation receipts, one unanswered invitation, zero commitment, both windows completed once, and a write-free final visit. Require the complete final `after/`, `privacy.json`, `windows.sqlite`, source-after and management records; supplemental summaries cannot replace missing captures.

Permissions must be measured under A, B and Core. Only B among these roles can read sealed private content; those files are not writable by B. B's own checkpoint is readable and writable by B, and inaccessible to A/Core. Record every probe result before judging it. Require normal exit of the original processes, absent trial units/cgroups, and unchanged real B and installed-entry trees outside the mount namespace.

The observed model-request conclusion is limited to the calibrated trial gateway, the no-NIC guests and unchanged provider ledgers. This is a bounded authored synthetic rule, not general model cognition, payment execution, host-loss recovery, management disconnection or a new memory-reclamation result.

On a failure, copy the stopped Inbox log into the outer evidence manifest, stop this attempt, perform only scoped cleanup, and retain the failed source, grant, logs and partial manifests. Never reuse a consumed grant or historical run identifier. Any subsequent attempt needs a new binding and a separately recorded decision to proceed. Do not change H39/H40's original `incomplete` summaries, create a new design version or modify B/P/Q/R.

## Relationship to the preceding failed attempt

Run `4bac4830a8ee495582a364a37b86d8a9` consumed its bootstrap and stopped after one rule publication at generation 5 because its restricted Inbox process could not import `client`. Its source directories were 0711 although the imported file existed and was readable. Its archives, clone and consumed grant remain unchanged. This attempt uses new run, invitation and grant identifiers and a new copy of the same authenticated H38 generation-4 anchor; it does not resume or reset the failed clone. The original root preflight is retained as an enrollment anchor; current host, boot, identity, complete original trees and resource headroom must match or be freshly checked before admission.
