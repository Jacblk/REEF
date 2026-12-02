# Capability interface: native Reef validation

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/NATIVE_RESULTS.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.

**Result: pass for the captured implementation.** The authorized Reef run
completed 90 tests with no skips and 31 native checks. Independent inspection
verified the archive contents, actual worker identities, original receipts,
isolated publications, and unchanged enrolled state. This is Linux process and
storage evidence; it is not a new Habitat or model experiment.

## Scope and source binding

The user authorized SSH access, changes on Reef, completion of the experiments,
and publication of the verified task changes. The operator checked the pinned
SSH host key, machine identity, existing account IDs, outer boot, enrolled head,
and installed entry before running the frozen source.

Run ID: `3be06b5aa2d34e1dae2a5c37ebcb6852`. Original capture timestamps are retained
in UTC: `2026-11-23T14:30:19.300157+00:00` through
`2026-11-23T14:30:34.013124+00:00`. Reef reported Python 3.14.4.

The source was installed in a fresh, root-owned directory with read-only source
files. The existing enrolled entry was not replaced. Deliberate publications
used independent synthetic histories; the enrolled generation-7 entry received
only current-rule, historical-rule, and original-receipt queries. Its existing
uncertainty safety-pause behavior remained enabled. Any enrolled-state change
would have failed acceptance and been retained, rather than cleared.

The interface implementation, adapters, and changed `WindowStore.lookup` match
the captured source hashes. After capture, the runner's foreign-account controls
were tightened to require a successful worker exit and an explicit raw denial,
because a Session-level `unknown` alone can also mean a worker failure. The
recorded denials are independently checked against the stricter criteria. This
verification-only update and the reusable offline verifier were validated
locally; they were not re-executed on Reef. The original frozen runner and its
raw observations remain in the evidence package.

## Observed results

| Suite executed on Reef | Passed | Skipped |
| --- | ---: | ---: |
| Capability interface, adapters, and runner admission | 44 | 0 |
| Existing revision store | 12 | 0 |
| Existing revision coordinator | 16 | 0 |
| Existing revision guest protocol | 9 | 0 |
| Existing persistent entry | 4 | 0 |
| Existing private-window ledger | 5 | 0 |
| Total | 90 | 0 |

The four root/account tests skipped by the earlier Windows run executed
successfully on Reef. The portable capability tests retain their documented
boundary substitutes; the separate native runner supplies actual-account
observations rather than relabeling those portable tests as isolation evidence.

The native runner recorded 29 private-entry worker observations. B ran as
UID/GID `981/981`, A as `982/982`, and Core as `994/979`; each worker had an empty
supplementary-group list. All four foreign-entry observations exited normally
and explicitly returned `unknown` with `writes_paused: true`. Separate actual
file-open probes denied both reads and writes. The foreign attempts did not
change their fixture.

Normal publication advanced a fresh history from generation 6 to 7, retained its
prior editions, returned the same receipt on exact retry, and rejected changed
terms. A separate fixture committed a revision before an injected lost reply;
a fresh Session recovered the original operation. Three publisher calls refer
to two distinct isolated revision operations, including the exact retry.
Deleting evidence in another fresh fixture latched a pause that survived both
process reconstruction and restoration of the missing bytes.

Four enrolled-B worker queries recovered the effective generation-7 rule,
original revision receipt, and historical rule. Both enrolled state and the six
installed entry modules matched their before/after inventories. The enrolled
head-file SHA-256 remained
`5aa9628993e626c0dfbea5ad6216b942fc3d4f30ec05b02f1724493747df40f0`.

The root supervisor registered one fresh wake-up opportunity with a five-second
delay and a five-second width. Original lookup matched the registration, and
conflicting terms were rejected. After actual monotonic-clock expiry, lookup
reported `expired` while the byte-identical SQLite record remained `pending`.
Claim, completion, invocation, and revocation fields remained empty.

## Retained evidence and independent verification

The private operator directory retains the following artifacts. These are
artifact labels, not repository-relative download links; raw private-state
evidence and machine-specific operator configuration are not published here.

| Artifact | SHA-256 |
| --- | --- |
| `source.tar.gz` (224 source members) | `c99533a4bf9adf154ff6fa66cfcc6b2e2cb5300b3e6cdf2ece258953e806a58e` |
| `payload.tar.gz` | `c65e9b7df53a8f379a25fa7325e2b984ed285116689a0dc5f2bb2ce70fc355fe` |
| `native-operator-proof.zip` (946,519 bytes) | `63f9663b0688c43d7d7538ecdf6c74117beebd8e8977c6a3bca0c1df557e7a1e` |

The proof archive contains 118 manifest-bound records plus its manifest,
including source, authorization bindings, command/exit records, raw test output,
worker responses, isolated final-state archives, the wake-up database, and
before/after inventories. The independent audit checks exact archive membership,
lengths and hashes, source bindings, all six test logs, all 31 check names, raw
worker identities and denials, publication receipts against the isolated
editions, enrolled-state equality, and the durable wake-up fields.

With the retained operator directory available, run from the project root:

```sh
python -I -B prototypes/capabilities/verify_native_proof.py \
  --operator-directory "$REEF_CAPABILITY_OPERATOR"
```

`REEF_CAPABILITY_OPERATOR` is an explicitly configured path to the retained
operator artifacts, including the transfer result, frozen-source manifest,
freeze summary, operator configuration, and proof archive. The verifier uses
only the standard library and does not import project code or execute archived
source. An optional `--out` writes a new audit record without replacing an
existing one. A corrupted archive is rejected.

## Limits and cleanup

Session `guest_boot` values in this run are host-process session nonces, not
observed KVM boots. The wake-up ledger belongs to the root supervisor; actual B
identity was established at the private-entry workers. No Habitat launch or
provider request was requested. QEMU snapshots contained zero processes before
and after the run; snapshots do not exclude transient activity between them.
Publisher events match isolated final artifacts but do not themselves include
the role path. The frozen publisher is restricted to its fresh scratch roles.

The first authentication attempt uploaded an earlier source package but timed
out at sudo, before deployment or experiments. Its local record is retained and
it contributes no native pass. The successful attempt removed that exact upload
after checking its digest. Its own upload was removed after validation. Scratch
fixtures were archived and removed by their scoped temporary-directory cleanup.
The frozen source deployment and private evidence remain available; no service
was installed or activated by this work.

The interface remains an in-process extension seam with `rules` and `wakeup`
adapters. Memory, model calls, and messaging are future adapters. This run does
not establish arbitrary rule revisions, host-reboot recovery, power-loss
durability, a network transport, or production authorization policy.
