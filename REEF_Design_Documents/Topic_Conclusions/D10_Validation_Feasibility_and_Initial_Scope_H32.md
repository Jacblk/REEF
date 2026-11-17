# REEF | D10/H32 | B revises its private plan and returns on its own opportunity

**Passed on Reef.** B saved a new version of its private plan, recorded why it wanted to revisit a deferred suggestion, and registered one opportunity to return. After the initiating driver exited and Windows management SSH disconnected, Reef started B once at the time it had registered. Under the new plan B adopted the original candidate as one pending private observation. Repeating the review left one decision for the revision and one task. The H31 deferral remained readable. New model requests on the measured path totaled **0**.

## Basis and authority

The operator authorized one bootstrap and the subsequent start on B's own grant. The operator supplied the bootstrap opportunity. B's first guest generated the next operation ID, specified its terms and confirmed the scheduler's receipt. A Reef-local transient service consumed that grant. The H30 window ledger, the H31 candidate and plan bindings, and the normal B KVM launcher supplied the existing mechanisms. D02/H2 treats the saved suggestion and B's current choice separately. D03/H1 assigns the activity and plan to B. [D02/H2, T04](D02_Cognition_Memory_and_the_Lightweight_Self_Model_H2.md) · [D03/H1](D03_Autonomy_Interests_and_Activity_Rhythms_H1.md) · [H30 scheduling trial](D10_Validation_Feasibility_and_Initial_Scope_H30.md) · [H31 deferral](D10_Validation_Feasibility_and_Initial_Scope_H31.md)

## Observations

Run `1f836f4ccefc4cc596ba950ca4c49321` ran on November 17, 2026 on one outer Reef boot. All clock times below are America/New_York (EST). Evidence paths in the table are relative to `t24/live/` inside `operator/reef-run-4.zip` in the restricted operator package.

| Check | Observed result | Evidence |
| --- | --- | --- |
| Revision in the first normal Habitat | B read the H30 plan and H31 deferral. At 08:14:40.121781 the guest sent its new private focus and reason. The prior rest decision had left a review pending, and B set aside one observation to reconsider. The B-owned worker committed the plan revision, parent references, reason and window intent before registration. Guest boot `e3f0198d-0ab3-488b-b3ad-912462501eff`, QEMU PID 8417. | `boot-1/guest-serial.raw`, `boot-1/events.jsonl`, `boot-1/private-checkpoint.sqlite` |
| Grant and release | B sent `REGISTER` at 08:14:40.196312, queried the same operation and confirmed its pending receipt at 08:14:40.209821. The private receipt and scheduler ledger agreed on the issuing guest, 120-second delay and 60-second claim window. The first Habitat released at 08:14:40.435295 with zero tasks. | `disconnect-ready.json`, `boot-1/post-release.json`, `events.jsonl` |
| Management disconnect | The original driver exited. At 08:14:45.804543 the Reef witness had confirmed both its pidfd exit and more than five seconds of continuous SSH absence. The witness tracked the original worker pidfds, port-22 connection, bound loopback relay, daemon inventory and boot journal. It recorded 1,335 samples through the final release. The largest sampling interval was 108.76 ms. | `admission.json`, `scheduler-identity.json`, `ssh/events.jsonl`, `ssh/offline.json`, `ssh/final.json` |
| Due start and candidate provenance | The scheduler committed one claim 23.262 ms after the grant became due on Reef's monotonic clock. A fresh B guest authenticated at 08:16:40.975697, checked its claim and the revised plan, then requested the candidate by its original model operation at 08:16:41.066861. The guest verified the decoded bytes against the original SHA-256. Guest boot `7ad74313-907c-421e-9fe7-f98e98f918a6`, QEMU PID 9786. QMP and open KVM descriptors bound both runs to their respective guests. | `due-claim.json`, `boot-2/consumed.json`, `boot-2/guest-serial.raw`, `boot-2/events.jsonl`, `execution-watch.json` |
| New choice, replay and release | At 08:16:41.106139 B adopted the suggestion under its new plan. It repeated the same review at 08:16:41.150575, read back the result and released at 08:16:41.438888. The separate postflight reopened one review and one private task. Replaying the claimed and completed window yielded no further claim. Both Habitats exited normally and their units and cgroups disappeared. | `boot-2/post-release.json`, `boot-2/private-checkpoint.sqlite`, `completion-replay.json`, `windows.sqlite`, `../separate-postflight.json` |
| Model egress and privacy | Neither guest issued `ASK`. Each QEMU had no NIC. After the opening loopback control, the gateway held at 1 packet and 51 bytes in each direction and four IP socket events through both releases. Closing calibration brought the totals to 2 packets, 102 bytes and eight events. Ten bound source files, the spent dispatch marker and nine provider-ledger files matched the preflight. B alone among A, B and ordinary Core could read or write its private store. None of these three roles could directly access the scheduler ledger. | `gateway-network.json`, `scored-start.json`, `released-1.json`, `released-2.json`, `scored-end.json`, `closing-control-end.json`, `privacy-after.json`, `../separate-postflight.json` |

## Evidence and verification

The Windows operator received Reef's authenticated seal through the VMX log at 08:16:41.868563. The collection login occurred at 08:16:43.389297. An independent verifier reconstructed the guest requests and replies, recalculated the revision digest from the exact fields, opened both SQLite checkpoint copies, compared the final copies with the separately reopened databases, and checked the scheduler and disconnect timeline. Before either boot, 59 isolated checks passed on Reef, including the three possible review outcomes, altered inputs, failed registration, a stale claim and rejection of unbound relay sockets. After collection, the operator verified the 45 live evidence files and reopened all 76 outer members and all 149 members of the ten nested ZIPs.

| Restricted artifact | SHA-256 |
| --- | --- |
| Operator package `g4-t24-plan-revision-evidence.zip`, 477,296 bytes | `960c0acd59186ddaf87453b7998b512bfcea2bb24f596354d9f55eecf19e4fc7` |
| Operator `archive-manifest.json` | `136861fb5da77bf183c014f4a2c15e2a594d71606e997e04fdc0b8379f659112` |
| Frozen arm sources `operator/source-3.zip` | `16e1aecb03786f8d121a245eb20787eb681a2c88c040f6c8d00fb7740801bec5` |
| Reef readback `operator/reef-run-4.zip` | `4960805f08135c1d43c3be81597b23902bfa22a817a9908063f9bb5388723188` |
| Live `evidence-manifest.json` | `173af3e8a7ed12df0f68f8b13ed27096a1670ea7f05d1672a2d85cbf98b4a5c4` |
| Independent reconstruction `operator/independent-revision.json` | `39b91d1d50b7d00dbd1db4d1a71e84112ad98d51d86afa08e88b973fa06885ac` |
| Original candidate bytes | `c15c69c811b6d8fc3d5ee505928932efb6ba0dacd5543e8b077d52c1c5f31695` |
| Historical H31 deferred checkpoint | `ab8dc1c6a9ea1e1a347c5d0c2e1c1c2be91f36bf153679b2ecc0bc70007b6e7c` |
| New private revision, canonical fields | `51d4497ae1753936a04f1e9496e585a6ed5475f2067241b91f7f65b6718335ef` |
| First and second released private databases | `ffc62eedf5d0987a5e63024639b58acb0ef2dace0b23d9188ad8e5bd03e681b9` and `e06a23dbf0dc3a6a4fc9151b63d391522b3103b57949386d3ea34ab528bedb31` |

## Scope and remaining questions

The guest used a prewritten rule that derives the revision and reason from the recorded rest and deferral. Its timing terms were fixed in that rule. The second guest applied a bounded choice to a synthetic note's saved candidate and created one private task. The observation itself remains pending. This trial covers review replay within the due boot and grant replay on one Reef boot. Open-ended deliberation, a Reef reboot, resuming a partially registered opportunity across boots, and recovery from a hung witness remain unverified. The model-request count covers these two Habitats and their gateway. The run adds no B/P/Q/R decision and identified no conflict in this scope. [Guest rule](../../prototypes/g4_cognition/revision_guest.sh) · [Private state and protocol](../../prototypes/g4_cognition/revision_store.py) · [Runner](../../prototypes/g4_cognition/revision_stage.py)
