# REEF | D10/H40 | B defers an ordinary invitation under its saved rule and recalls it

**Passed on independent readback across a repaired continuation.** Three normal B Habitats used the same frozen image. Visit A opened the preserved generation-5 rule by identity, published B's contact and registered two single-use opportunities. A ordinary invitation arrived while B rested. Visit B discovered it through B's authenticated inbox, recomputed its terms, chose `DEFER`, and saved generation 6 once; the original-operation lookup and the identical retry returned the same receipt. Visit C recalled the deferral, matched invitation, terms, rule and reason, reread the unanswered queue row and the H37 and fern records, and released without a save. [Acceptance terms](../../prototypes/g4_cognition/BINDINGS.md#b-defers-an-ordinary-invitation-under-a-saved-private-rule) · [H39 starting state and attempt 1](D10_Validation_Feasibility_and_Initial_Scope_H39.md)

The continuation run `08c0869b0d12491125d2f2090f2de143` took place on November 18, 2026 from 04:17:59.821984 to 04:21:48.083746 EST (America/New_York) on Reef boot `ea719d56-b2ab-4b5c-b720-f01dd13b1d12`. Rule adoption belongs to attempt 1 (H39): generation 4 -> 5. This continuation covers generation 5 -> 5 -> 6 -> 6. Paths in the table start at `operator/attempt-5/` inside the restricted `g4-private-return-continuation-evidence.zip`.

| Check | Observed result | Original evidence |
| --- | --- | --- |
| Starting state | The preserved generation-5 head `2fa6e213…`, rule edition, rule operation `451df584…`, rule SHA-256 `5d622028…` and contact `8be0b963…` matched H39. The generation-4 anchor `5f22e61d…` and the H37 plan and note editions were unchanged. No deferral, opportunity or invitation existed. | `reef-run-5.zip` → `origin.json`, `binding.json`, `private-before.json` |
| Visit A: contact and two opportunities | One operator bootstrap started B; the guest authenticated at 04:18:00.943896. B opened by identity, read the index, source, fern record and adopted rule, published its contact, registered `visit-2` (90 s delay, 45 s width) and `visit-3` (200 s delay, 45 s width), confirmed both intervals, found its inbox empty and released at 04:18:01.527753. Generation stayed 5; no private publication occurred. | `boot-1/guest-serial.raw`, `boot-1/exchange.jsonl`, `registrations.jsonl`, `boot-1/post-release.json` |
| Invitation while B rested | A submitted `dc9ed57c…` with one body; an identical retry returned the same queue receipt. The inbox held exactly one `unanswered` row. The private head did not change and no QEMU started during delivery. | `invitation.json`, `inbox-after-invitation.sqlite`, `execution-watch.json` |
| Visit B: actual deferral | At the first opportunity the guest authenticated at 04:19:32.101346 and B read the invitation through its authenticated inbox, recomputed terms SHA-256 `f8ed9486…`, evaluated its saved rule and emitted its own `DEFER`. It saved generation 6 at head `9a53e401…` under operation `43b8d6da…`; the original lookup and the identical retry returned the same receipt. The queue row stayed unanswered; C1 is zero. | `boot-2/guest-serial.raw`, `boot-2/exchange.jsonl`, `publications.jsonl`, `after/` |
| Visit C: read-only recall | At the second opportunity the guest authenticated at 04:21:22.089347 and the same image reopened generation 6, recovered the deferral and its original operation from private state, matched invitation, terms, rule version and reason, observed the same unanswered invitation, reread the H37 plan and note and the fern record, and released at 04:21:22.791287. No save or registration occurred. | `boot-3/guest-serial.raw`, `boot-3/exchange.jsonl`, `after/storage.json` |
| Replay and quiet interval | Both consumed opportunities replayed through the retained ledger and returned no claim. The scheduler polled for 25 seconds (04:21:22.856774–04:21:48.004543) without a new claim or start. | `opportunity-replay.json`, `quiet-observation.json`, `windows.sqlite` |
| Post-trial controls | On the final generation-6 state the original deferral request was re-authorized; the root publisher returned the identical receipt; the head and both editions stayed byte-identical; a changed reason returned `unknown`; deferral, plan, note, index and fern lookups plus the historical `decide` matched. **44 existing regression tests in nine modules passed** (persistent, follow-up and index stores; idle, follow-up and return guest shells; cognition service; inbox and preference services). | `post-controls.json`, `regression.json` |
| Release and current execution | Each of the three QEMU processes exited through B's `CLOSE`/`POWEROFF`; management reported `success`, status 0, main PID 0, matching invocation and no cgroup. The independent read found no QEMU and no trial unit. Exactly three measured QEMU executions (PIDs 12740, 12775, 12812) were observed between the version-only controls. | `boot-*/unit-journal.raw`, `management-release-*.json`, `execution-watch.json`, `verification.json` |
| Model, privacy and historical files | The guest had no NIC on all three visits. The nine historical provider-ledger files kept their hashes. A and ordinary Core could not read the rule offer or the generation-6 edition; B could. The fern database, index edition, plan and note editions, sealed source and H37 ledger kept their digests. Zero model requests on the measured path. | `boot-*/network-scope.json`, `sources-before.json`, `verification.json` |

### Attempts and repair

Attempt 1 (H39) published the rule at generation 5 but stopped before the invitation because the inbox directory could not be traversed by its evaluator. Attempts 2 and 3 stopped at driver-side inbox API defects (name collision, then a missing method) before any private write. Attempt 4 completed Visit A and delivered the invitation, reached B's `DEFER`, then failed because the root publisher repeated an inbox check under the wrong identity. Attempt 5, with the publisher restricted to applying the B-authorized request, completed all three visits.

The stage summary for attempt 5 says `incomplete` because a driver assertion read the execution observer's verdict inside the observer block, before the block set it. The observer itself recorded exactly three measured executions and the independent postflight then passed 19 of 19 checks. This is a driver assertion placement defect, not an execution anomaly.

### Post-trial controls

After the three visits ended, the persisted entry was exercised again without starting a Habitat. The original `submit-defer` request re-authorized under B's identity, and the root publisher applied it as an exact replay: the returned receipt, head and both editions were byte-identical, so no second publication occurred. Changing the reason while keeping the operation returned `unknown` with writes paused. Lookups by the original operation for the deferral, plan, note, index and fern, and the historical `decide` request, all matched the retained records.

The affected regression suites then ran on Reef in a writable copy of the frozen source: 44 tests in nine modules, all passing. They cover the persistent, follow-up and index stores, the idle, follow-up and return guest shells, the cognition service, the inbox and the preference service.

### Uninterrupted 4 → 5 → 6 → 6 confirmation

Because attempts 1 and 5 split the generation sequence, a separate isolated copy of the H38 generation-4 state was mounted over B's registry inside a private mount namespace and the whole trial was run once. Run `67cf83a71cc46e3ce9d8aefe5a4f5db5` took place on November 18, 2026 from 04:51:14.429128 to 04:55:03.060553 EST on the same Reef boot. Visit A published the rule (4 -> 5), Visit B deferred the new invitation (5 -> 6) and Visit C recalled it (6). Exactly three QEMU executions were measured, both opportunities replayed empty and the 25-second quiet interval held.

The stage summary says `incomplete` because the privacy probe used a wrong variable name after the final capture. The corrected independent probe and sixteen other checks passed 17 of 17. The real enrolled B was not modified by this isolated run and remains at generation 6 with the deferred invitation.

### Scope and limits

The rule is a bounded authored local fixture, not a general preference; it was created and adopted during this trial's attempt 1. Deferral leaves the invitation unanswered and creates no commitment. Zero model requests applies to the measured path. The SSH management connection stayed open for the runs and the collections. The continuation's scored interval is 3 minutes 48.262 seconds. The recorded generation sequence is 4 -> 5 for attempt 1 and 5 -> 5 -> 6 -> 6 for this continuation; a single uninterrupted run from generation 4 was not achieved because attempt 1's failure was preserved rather than rolled back.

### Archive and readback

The restricted package contains both attempts, both frozen sources, the pre-run terms for each attempt, the identity gates, the failure summaries for attempts 2–4, the independent verification, the post-trial controls, the regression results and the isolated uninterrupted 4 -> 5 -> 6 -> 6 run. The package reopened with 16 outer members and 832 nested members (34, 63 and 85 evidence members; 209, 218 and 223 source members); every member and nested member was recomputed.

| Artifact | SHA-256 |
| --- | --- |
| Restricted `g4-private-return-continuation-evidence.zip`, 2,499,538 bytes | `1713b88484aa438ca621991367985599081636d03e3975a8044cd418c534cfd6` |
| `archive-manifest.json` | `de381a209bd9749e68ac0b96588b843d1e78c7bdfe0bcf1f5bf3ab0c6006e7b6` |
| Isolated 4->5->6->6 evidence `operator/isolated-4to6/reef-run.zip`, 83,929 bytes | `1f53c6deb208145fc7ff37a9adbccb3c0ba590a9a8e773e4e80a5a9e3b298cdf` |
| Isolated verification `operator/isolated-4to6/verification.json` | `d528aafcb3e9bb8b7d239f7457e0ec32bd4dcb07e32cab5b9a10409cf7dc4323` |
| Isolated source `operator/isolated-4to6/source.tar.gz`, 774,194 bytes | `666b4a3715d7534ce66a1614e1b06abd57e7f76c805caa0558771d606a15d6b9` |
| Post-trial controls `operator/attempt-5/post-controls.json` | `f6aefeda99b8ba85f715ee79aff5c6dd331606a067ac2a1ad4cc89c3ffc2c950` |
| Regression results `operator/attempt-5/regression.json` | `d488f513a23f67dd8e5a8e8efdec6ae93d5680af17ba7899612b50f26c50e960` |
| Attempt-5 evidence `operator/attempt-5/reef-run-5.zip`, 60,014 bytes | `fe5b193be84f7c8daecb07e6019566cba43883fee7075f2f73e43c524920af86` |
| Independent verification `operator/attempt-5/verification.json` | `268406c4fc739521119c061d58be98282ef3a22b906ac6574647089427ce4945` |
| Attempt-5 frozen source `operator/source-5.tar.gz`, 3.0 MB | `ff2ec639f909ad875031fba98813f3095fd204709b1591a093bce4fb78f810f7` |
| Attempt-5 terms `operator/continue-terms.md`, 2,923 bytes | `993fac87401d5f55616c0878799ebb4db677db5b4df084ec4b994a574062a95b` |
| Attempt-1 evidence `operator/attempt-1/reef-run-1.zip`, 39,523 bytes | `9f7bbcc1bbf0835d5468d6245d81ff7b3a6b23d4cacb1836bdeccf753255ef0e` |
| Attempt-1 frozen source `operator/source-1.tar.gz`, 729,306 bytes | `5567d58e69d6359d2a1ba094f1e4a48c9adf3dff54d4ebb0e9130c7fe887d11e` |
| Generation-6 deferral edition | `9a53e401434be5cfab7804ea741ab8618b41dcd5c867d2661df8db0559fe5b48` |
| Generation-5 rule edition, unchanged | `2fa6e213749f56c7befb965e7f3a7a594aa05e214b9924c3b0cdfb9ce9cf4715` |
