# REEF | D10/H34 | B resumes completed private work and chooses rest

**Passed on Reef.** At one fresh, authorized KVM start, B opened its private state without supplying a task identifier. Its entry returned the original operation, the H32 plan revision and the completed H33 result. Two lookups returned the same specimen digest and readings of **9 mm and 13 mm**. B recorded a choice to rest. Replaying the decision and reading it after release found one completion, one disposition and no follow-up intent. New measurements, new observation results and model requests on the measured path each totaled **0**. [H33 observation](D10_Validation_Feasibility_and_Initial_Scope_H33.md) · [G4 activity cycle](D10_Validation_Feasibility_and_Initial_Scope_H1.md) · [Experiment specification](../../prototypes/g4_cognition/BINDINGS.md)

## Experiment

The operator selected B's verified H33 checkpoint as current for this trial. A root-owned file pinned the digest of B's selection record, which named the source format, file and content hash. A B-owned worker checked that selection, verified the historical source and exposed the completed task through a common entry. The earlier checkpoint remained read-only. New private storage held the imported completion and B's disposition. The Habitat received the original operation and result over its authenticated private channel. Its executable contains no fern-specific task ID, plan digest, readings or expected sample hash. [Private receiver and format adapters](../../prototypes/g4_cognition/resume_store.py) · [Normal guest entry](../../prototypes/g4_cognition/resume_guest.sh) · [Protocol](../../prototypes/g4_cognition/resume_protocol.py)

Run `47c9249055c04aac96c8df13fbbc1750` took place on November 17, 2026. All times below are America/New_York (EST). Evidence paths are relative to `t24/` inside `operator/reef-run-2.zip` in the restricted package.

| Check | Observed result | Raw evidence |
| --- | --- | --- |
| Stale selection before launch | B could read the older H32 database, and its original pending task was present. An isolated B directory offered that selection while the independent pin still designated H33. Initialization, open, an attempted disposition write and a fresh open each returned `unknown` with writes paused. Each request ran in a fresh B worker. The directory kept only its original selector, with the same digest throughout. | `live/stale-control.json`, `live/stale-selection.json`, `live/current-selection.json`, `h32-private-origin.json` |
| One fresh B Habitat | Reef consumed one operator opportunity at 08:58:57.637670. The execution observer saw one scored QEMU, PID 11603 under B's UID 981. QMP reported KVM enabled and present, and QEMU held a KVM descriptor. At 08:58:58.336629 the new guest authenticated as boot `9f588e78-ecba-42ff-bf5a-8d78ca3221ca`, distinct from the H33 guest. | `live/boot-1/opportunity.json`, `live/boot-1/consumed.json`, `live/execution-watch.json`, `live/boot-1/events.jsonl` |
| Resume through the normal entry | B sent `OPEN` and learned the original operation. It sent two lookups at 08:58:58.386786 and 08:58:58.462792. Both replies contained the same operation, current checkpoint, plan revision, source reference, complete status and result bytes. B decoded the result, verified its digest and included that digest in its decision request. The independent verifier compared the returned bytes with the separately read H33 row. | `h33-private-origin.json`, `live/private-before.json`, `live/boot-1/guest-serial.raw`, `live/boot-1/events.jsonl` |
| Rest, replay and release | The plan covered one observation, already complete. B's bounded rule chose rest with no future intent. Its two identical decision requests and final decision query received the same disposition. The original QEMU exited normally at 08:58:58.815567. Its unit and cgroup disappeared. A separate process reopened the private database at 08:58:59.086138 and found one completion and one rest decision. The snapshot and retained database matched by SHA-256. | `live/boot-1/exchange.jsonl`, `live/boot-1/post-release.json`, `live/boot-1/private-checkpoint.sqlite`, `separate-postflight.json` |
| Effects and privacy | The seven guest requests comprised one open, two result lookups, two disposition reads and two disposition writes. The entry provided no sample input, measurement command or grant-issuance operation. QEMU had no NIC. The gateway stayed at 51 bytes and one packet in each direction and four IP socket events throughout the scored interval. Both loopback controls advanced the counters. Only B among the A, B and ordinary Core principals could read or write the private continuation store. Thirteen historical source files, the spent dispatch record and nine provider-ledger files matched before and after the run. | `live/boot-1/network-scope.json`, `live/scored-start.json`, `live/scored-end.json`, `live/closing-control-end.json`, `live/privacy-after.json`, `original-before.json`, `original-after.json` |

## Reuse and scope

Before granting the boot, 80 isolated checks passed on Reef. In one control, the same shell, wire protocol and SQLite worker opened a completed page-indexing task with a different operation, plan and result schema. Its plan selected closure. Another control saved a distinct follow-up intent and then re-entered with an existing disposition without a second write. These were shell and database controls. The single live Habitat exercised the H33 input and rest path. [Guest controls](../../prototypes/g4_cognition/test_resume_guest.py) · [Storage controls](../../prototypes/g4_cognition/test_resume_store.py) · [Single-boot driver](../../prototypes/g4_cognition/resume_stage.py)

The reusable entry currently handles one bounded completed record, with adapters for the historical observation and a generic record with named result fields. The operator supplied the current checkpoint binding. The stale control covers a conflicting selector under a fixed trusted pin and fresh worker processes on one outer Reef boot. Discovery of the latest state after loss of that pin, rollback of the new disposition database itself, host power loss and open-ended deliberation remain unverified. Management SSH stayed connected during this run. This evidence contributes to the G4 activity cycle under the existing B/P/Q/R decisions.

## Evidence

An independent verifier reconstructed 20 serial protocol frames, matched all 11 guest-originated frames to raw serial bytes, checked the four stale replies and independently reopened the released SQLite snapshot. It verified all 29 live manifest entries. Archive readback covered 46 outer members and all 130 members of the four nested ZIPs.

| Restricted artifact | SHA-256 |
| --- | --- |
| Operator package `g4-normal-resume-evidence.zip`, 304,009 bytes | `141bb4bd9270892da6af2f26d70c3e280299987e63325a6fc734f291e335ac62` |
| Operator `archive-manifest.json` | `a62aa882bf3a983ac532c61f243c0de5a89bedabc674630eafc15813a3b4fff2` |
| Acceptance terms frozen before launch, `operator/accepted-design.txt` | `3f071dd9e2bb2554634b4d77cbdba01f58c0e0d9d0f86a25de9c306233f1e7a1` |
| Frozen source packet `operator/source-2.zip` | `e7b492b864a3b61c509ac28321d6ffbb25effe2f7733e1dafc8f888ea29937fa` |
| Reef evidence readback `operator/reef-run-2.zip` | `37b06ba556f681b0096041258de58e0d213d964e18e1a7d594827c7c40d4b465` |
| Live `evidence-manifest.json` | `d816026c1269f552773f87f7565af73b918ea4976bd06922b8ab40bc31607f83` |
| Independent reconstruction `operator/independent-resume.json` | `d14fdfdba14144f08f29294f6493459276ac7f606d815816deda4d976e1d056d` |
| Selected H33 checkpoint | `6d5484a5dc5a65885517739dd27d32b649a123136b876679ab0591c866314648` |
| Canonical result returned to the guest | `6d8348832c6944363400a44fb9a04c2ce7721591b21a31d39c377350c7ae6340` |
| Released continuation database | `45ff35f0fb37af935946c6bb4bdad57f9764210335e5fc883ad62f018e8b75fb` |
