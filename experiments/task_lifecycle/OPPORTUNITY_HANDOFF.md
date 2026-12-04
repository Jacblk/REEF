# Coordinator loss after stopped-period delivery

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/OPPORTUNITY_HANDOFF.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.
> Do not run `prototypes.*` from this tree. Current registry command: `python -B -m reef.members`. The path under development is `python -m reef.brains.agent`.

This experiment extends the [stopped-Habitat opportunity contract](OPPORTUNITY_SPEC.md). B adopts one finite wake policy and exits. A submits one non-binding request. After the message and its receipt reference are durable, an external observer checks the stores for the original receipt and the absence of any claim or launch. It kills the receiving coordinator, waits for its process to exit and then starts a new coordinator in the same outer boot. The successor looks up the original receipt and checks current authority before dispatch.

| Policy when the successor takes over | Required outcome | Wake claims | Wake launches | Total B starts |
| --- | --- | ---: | ---: | ---: |
| Valid | B reads the original request and records one independent `declined` decision | 1 | 1 | 2 |
| Revoked during coordinator downtime | The original message remains available and the task stays at its initial version | 0 | 0 | 1 |
| Expired during coordinator downtime | The original message remains available under its separate retention term and the task stays at its initial version | 0 | 0 | 1 |

All three cases require zero provider requests and no additional effects on replay. The first B start is the policy-adoption visit in each case. The observer and the underlying stores remain available throughout. The fault precedes the first wake claim.

## Local process verification

Run from the repository root with Python and a POSIX-compatible shell. The driver starts actual coordinator and guest-shell processes. Local guest identities and resource observations are substitutes. Each case needs a new output directory.

```sh
proof_parent=$(mktemp -d) || exit 1
for case in valid revoked expired; do
  python -B -m prototypes.capabilities.task_opportunity_handoff_local --case "$case" --out "$proof_parent/$case" &&
    python -I -B prototypes/capabilities/verify_opportunity_handoff.py "$proof_parent/$case" || exit 1
done
```

## Native KVM verification

The native driver accepts `--inspect`, `--prepare` and `--binding`. Inspect from the frozen checkout, then prepare a fresh, separately identified binding for each case with its actual accounts, outer boot, source, independent decline rule and finite run budget. Prepare the expiry case immediately before execution so that the policy is still valid at the cut. The three cases together allow four B starts and zero provider calls. The native launcher rechecks admission before consuming a launch reservation.

```sh
python -B -m prototypes.capabilities.task_live_opportunity_handoff --help
python -I -B "$REEF_NATIVE_PROOF_DIR/source/prototypes/capabilities/verify_opportunity_handoff.py" \
  "$REEF_NATIVE_PROOF_DIR" \
  --expected-binding-sha256 "$REEF_APPROVED_BINDING_SHA256"
```

For the offline check, verify the case's restricted ZIP against the digest in the [native results](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/Opportunity_Handoff_Results.md) and extract it. Set `REEF_NATIVE_PROOF_DIR` to the extracted directory containing `manifest.json` and `REEF_APPROVED_BINDING_SHA256` to its independently retained binding digest. The command runs the frozen verifier from that export. It checks original SQLite records, process identities and exit order, guest observations and replay. Native captures also require KVM execution and preservation evidence.
