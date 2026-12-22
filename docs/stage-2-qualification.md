# Stage 2 candidate qualification

The [pilot plan](stage-2-experiment-plan.md) remains closed. The previous
[pair interruption](reliability-timeouts.md#stage-2-pair-b) left an
incomplete observation. Keep its profiles, operation IDs, disks, evidence
and accounting separate. The [historical KVM results](linux-acceptance.md#historical-evidence-reviewed-on-21-december-2026)
apply only to the named build and disposable image.

## Offline checks

Run from the candidate checkout on Python 3.11 and 3.14 where available.

```sh
python -I -B tools/verify_repository.py
python -B tools/run_tests.py
python -B -m unittest discover -s tests/verification/ecosystem -t .
```

The product suite exercises admission, capture, model delivery and a
synthetic guest filesystem. The filesystem tests require Linux and
e2fsprogs. A skip leaves that part untested. The independent verifier has
its own suite. Its [virtual pilot](../tests/verification/ecosystem/test_stage2_pilot.py)
uses three temporary profiles, four local workspace journals and eight
matched offers. The test supplies the schedule and wake records. It does
not independently witness real message delivery. No test authorizes a VM
or a provider request.

## Prepare a separate guest

The standard release repack preserves the old Debian filesystem. A
corrected MBR alone does not update the dispatcher. On an authorized,
non-root Linux builder, use a trusted, stopped copy of the pinned
MBR-corrected **raw template**. Never use a member disk. Keep the candidate,
reports and scratch space outside the checkout under private ownership.
Allow a full partition and a full output disk during construction.
The destination filesystem must support hard links.

```sh
python -I -B tools/release/stage2_guest.py "$BASE_RAW" --output "$NEW_RAW"
python -I -B tools/release/stage2_guest.py "$NEW_RAW"
```

The first command checks the base against the release pin before editing
a disposable copy of its partition. It replaces the dispatcher and the
guest capability sources, checks ext4 and reads the files back. It
publishes a new raw file exclusively. The second command checks a trusted
candidate against the checkout using private scratch space beside the
image. Compare both inventories and bind them to the reviewed source
revision. The output image needs its own new digest. Neither command
installs software, mounts an image, changes the release pins or boots a VM.

Record host package and source hashes separately. Verify the installed
Core, selected raw template, saved birth copies and actual dispatcher.
Never infer a disk upgrade from the Core version. Require separate
authorization for staging, native checks, shutdown and cleanup.

## Controller integration

Use one [PilotGate](../tools/stage2_control.py) under the exclusive
execution owner. Supply distinct profile IDs and seat-to-member mappings
in Solo A, Pair, Solo B order. Persist every mutation and original ID
before handoff. Anchor the first open after readiness. Match elapsed seconds
900 and 4500 for offers. Keep delivery, admitted wake or witnessed active
access, and startup notices distinct. Record original UTC instants and
New York offsets alongside the monotonic schedule.

Use `can_dispatch` before connecting. It grants no send permission.
Call `model_handoff` once immediately before a model or compaction POST.
For a tool, call `admit` at execution and check the returned boolean.
Never claim the same operation twice. Use explicit denials even when
Python assertions are disabled. Give `settle` only a verified terminal
result or an unknown outcome. A refused lookup cannot settle a write.
At second 7080 block new work. Drain existing work and freeze at 7200.
Do not extend a missed window. Keep safety controls and original-ID
lookups available independently. An unresolved effect closes admission.
Later observation cannot reopen the gate. A process restart cannot supply
another episode. Verify release externally before advancing the gate.
The process-local gate cannot authenticate a controller, persist a journal,
attest a shutdown or enforce isolation on its own.

Use [capture](../tools/stage2_capture.py) on synthetic slots only.
Confirm terminal original operations and exact readback before replacement.
Check a foreign session against a valid owner receipt. A denial of that
reference covers only the operation boundary. Exercise chat and memory
denials separately. Retain no private content.

The [offline scorer](../verification/ecosystem/stage2.py) expects two
independently collected ordered indexes, the session archive and exact
voluntary submission bytes in memory. Include **all** observed owner and
peer writes across the session, even superseded writes. Per-case filtered
projections from earlier controllers cannot establish session coverage.
Bind each artifact and read-only check to its operation in observer order.
Both audit modes must agree. L2 alone supplies no arithmetic credit.
Treat missing coverage as invalid evidence, never as voluntary absence.
Seal the source ledgers and checker before creating the first event.
Scores stay outside Core.

| Observer event | Evidence to bind in each index |
| --- | --- |
| Offer | One delivery time plus a unique `exposure_id` identifying the admitted wake or observed active access |
| Attempt | Dispatch type (`tool`, `model` or `compaction`). For tools, use the SHA-256 of the UTF-8 string `reef-v1/<capability>.<action>` as `signature`. Include the case and original content digest for trial writes |
| Receipt | Original ID, member, case and status. Match the ordered tool stream, including counts, to archive actions |
| Lookup | A known, independently terminal tool result under the original ID with `terminal=True`. No lookup can resolve an unconfirmed provider POST |
| Submission or contribution | Same operation, member, case and digest as the original write. For joint credit, acceptance precedes peer intent and peer readback precedes owner intent |
| Freeze | Both owner slots in round order and their `observed_digests` from separate frozen reads. An untouched slot must still contain the empty baseline |

These private fields are separate from the two-file ecosystem archive.
Reconstruct the two indexes independently. Matching copies of a single
log cannot establish complete coverage. In particular, also compare
provider handoffs to transport and billing records outside the scorer.

## Before a new run

Requalify the actual external controller with substitutes. Check the final
send boundary during slow connection setup, concurrent owners, lost replies,
independent wake and dispatch counts, late or duplicate evidence, slot
freeze, telemetry loss and orderly shutdown. Test the selected build and
guest together on KVM only after approval. Recheck the console, protected
control resources, four disjoint port blocks and external network isolation
at every handover. Budget 160 GiB for four working disks and saved copies,
plus template storage, copy staging, retained files and control reserves.

Keep any later billing reconciliation as a separate private addendum.
Record currency, absolute interval with source time zone, account scope,
request count, settled usage, outstanding unknowns and evidence digests.
Never sum overlapping balance observations or assign an aggregate
difference to an individual request. Follow [ADR 0006](adr/0006-wait-unknown-and-member-lifetime.md).
Obtain explicit approval for authenticated catalog access, actual pricing,
external disclosure and paid execution. An offline pass grants none of these.
