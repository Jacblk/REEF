# REEF | D10/H33 | B completes its private fern observation

**Passed on Reef.** B used one fresh run opportunity to reopen the private task it had adopted in H32. Its current plan called for one observation. From a sealed synthetic specimen, B measured frond A at **9 mm** and frond B at **13 mm**. It saved both readings, their unit and the specimen digest together with the task's completion. The gateway withheld the first successful save response. Both a query by the original operation and an identical retry returned the same result. A separate read after Habitat release found one completed task with one result. The measured model-request count was **0**. [H32 task origin](D10_Validation_Feasibility_and_Initial_Scope_H32.md)

## What B measured

The sample is a 172-byte text drawing with a labeled ruler and two labeled fronds. Each ruler or frond occupies a row on the same column grid. The two ruler ticks are 10 column intervals apart and represent 5 mm. The distances from base to tip are 18 intervals for A and 26 for B. Multiplying by 0.5 mm per interval gives the two recorded lengths. The shell running inside B decoded and hashed the delivered bytes, then found the ticks and endpoints. The gateway supplied the sample bytes without supplying the answers. [Sealed sample](../../prototypes/g4_cognition/fern_sample.txt) · [Guest rule and measurement](../../prototypes/g4_cognition/observation_guest.sh)

## Observations

Run `ed93fa47439d493db3e466ff8af3c642` took place on November 17, 2026. Times below are America/New_York (EST). Evidence paths are relative to `t24/` inside `operator/reef-run-3.zip` in the restricted operator package.

| Check | Reading and verdict | Raw evidence |
| --- | --- | --- |
| Task and plan | The live H32 database matched its sealed final checkpoint. It held one adopted task with the original operation and the revised plan. In the Habitat, B requested its operation reference, used it to read the pending task at 08:39:39.382384 and checked the returned revision against the pinned H32 digest. B's worker opened the H32 bytes read-only and used a fresh private database for progress. | `h32-private-origin.json`, `live/private-before.json`, `live/boot-1/events.jsonl` |
| One authorized start | The sample was frozen at 08:39:38.470036. The new grant was consumed at 08:39:38.666423. The execution observer found one scored QEMU PID, 10939. QMP reported KVM enabled and present. The process held KVM, VM and vCPU descriptors. Guest boot `83daf283-6019-48bf-932d-6e42318e3190` answered its serial challenge under B's bound Habitat identity. | `live/binding.json`, `live/boot-1/opportunity.json`, `live/boot-1/consumed.json`, `live/execution-watch.json`, `live/boot-1/events.jsonl` |
| Measurement and first save | B requested the sample at 08:39:39.424753 and sent its first save at 08:39:39.444467. The B-owned worker committed both measurements and the completion flag in one SQLite transaction. At 08:39:39.479206 the gateway recorded the successful commit and withheld the response. | `live/fern-sample.raw`, `live/boot-1/guest-serial.raw`, `live/boot-1/events.jsonl`, `live/boot-1/exchange.jsonl` |
| Lost receipt and replay | No gateway response was sent between the first save and B's lookup at 08:39:41.456813. A fresh worker queried the original operation. The gateway returned the completed result at 08:39:41.493226. B repeated the original save at 08:39:41.504297 and received the identical response. | `live/boot-1/events.jsonl`, `live/boot-1/exchange.jsonl`, `live/boot-1/private-checkpoint.sqlite` |
| Release and independent read | The original QEMU exited with status 0. At 08:39:41.695425 its cgroup was gone. At 08:39:41.949491 a separate process reopened the B-owned database and found one row carrying the original operation, revision, specimen digest, both readings, unit and complete status. It passed SQLite integrity checking, matched the released snapshot byte-for-byte and the QEMU inventory was empty. | `live/boot-1/events.jsonl`, `live/boot-1/unit-journal.raw`, `live/boot-1/post-release.json`, `separate-postflight.json` |
| Privacy and model egress | Of A, B and ordinary Core, only B could read or write the private directory and database. QEMU had no NIC. Between calibrations the gateway remained at 1 packet and 51 bytes in each direction and four IP socket events. The closing control advanced these to 2 packets, 102 bytes and eight events. The 12 bound source files, spent dispatch record and nine provider-ledger files matched across the trial. | `live/privacy-before.json`, `live/privacy-after.json`, `live/boot-1/network-scope.json`, `live/scored-start.json`, `live/scored-end.json`, `live/closing-control-end.json`, `original-before.json`, `original-after.json` |

## Verification and evidence

The first transfer intended for execution stopped in its prelaunch test suite. Its frozen sources omitted a historical test dependency, `rehearsal_witness.py`. Its separate postflight found no trial checkpoint or QEMU, and its archive contains no live stage. The corrected transfer added that one file. All 58 earlier source members were byte-identical, including the entry point. Both transfers are preserved.

Before the single boot, Reef passed 68 isolated checks and tested the stock guest BusyBox against the sealed ruler and a silent two-second read. The deferral control kept the task pending with zero results. A changed sample stopped the guest before any save. The live guest followed its execution rule. The original H32 checkpoint stayed available as a historical record. [Private storage and replay](../../prototypes/g4_cognition/observation_store.py) · [Runner](../../prototypes/g4_cognition/observation_stage.py) · [Bindings](../../prototypes/g4_cognition/BINDINGS.md)

The independent operator verifier reconstructed 17 protocol frames, matched all 10 guest frames against the raw serial capture and measured 2.012381646 seconds between the first save request and the lookup. It recomputed the lengths from the captured sample, compared the SQLite row with the separately reopened database and verified every live manifest entry. The operator reopened all 53 outer archive members and all 194 members of the six nested ZIPs.

| Artifact | SHA-256 |
| --- | --- |
| Restricted operator archive `g4-private-observation-evidence.zip`, 474,615 bytes | `7c8919bed2bfb1408421a752faf3600a6268b944b8a0ee0bb0e87ade65b5ad3f` |
| Operator `archive-manifest.json` | `9493079410180c082f0857898e37fa56dbffd7ee2e92f4f1db1aa0807b47bf08` |
| Independent reconstruction `operator/independent-observation.json` | `40e44ac68dcf96daaa6b474c63f6ab3111639d314405723a890c1ff0a249c8f8` |
| Sealed specimen `fern-pair-01` | `2df9b76bc1227245bd2f9b1d0b744c005a9d4ddfc0b08a814df2da9f0d47d473` |
| H32 source checkpoint | `e06a23dbf0dc3a6a4fc9151b63d391522b3103b57949386d3ea34ab528bedb31` |
| H32 plan revision | `51d4497ae1753936a04f1e9496e585a6ed5475f2067241b91f7f65b6718335ef` |
| Corrected frozen sources `operator/source-3.zip` | `fb1f3b9913728c9c155326915e4151dedb2c7c8e1e5c787246afd553281d8376` |
| Reef readback `operator/reef-run-3.zip` | `98aaeebad6f4a32dcebf88d157bf4a1ce1c3b9aec1bb737941e62264cfad25f2` |
| Live `evidence-manifest.json` covering 26 files | `91b24965a1002a45e939205e0357afb791e0dd98571d0f110eb6048b4fa1eab0` |
| Released private database | `6d5484a5dc5a65885517739dd27d32b649a123136b876679ab0591c866314648` |

## Scope

B applied a prewritten rule to its own stored plan and a single synthetic sample. The two lengths describe one time point. A claim about daily growth would require comparable measurements at later times. This run exercised a lost response during normal execution, same-boot query and retry, and an independent database read after normal exit. Another guest boot, crash durability and recovery after a Reef restart remain untested here. Management SSH was connected for this trial. The result contributes evidence to G4 within the existing design decisions.
