# REEF | D10/H40 | B defers an ordinary invitation under its saved rule and recalls it

**Partial acceptance after archive review.** Three normal B Habitats used the same frozen image. Visit A opened the preserved generation-5 rule by identity, published B's contact and registered two single-use opportunities. An ordinary invitation arrived while B rested. Visit B discovered it through B's authenticated inbox, recomputed its terms, chose `DEFER`, and saved generation 6 once; the original-operation lookup and the identical retry returned the same receipt. Visit C recalled the deferral, matched invitation, terms and rule version, reread the unanswered queue row and the H37 and fern records, and released without a save. The archived guest did not consume or compare the saved reason, so the required guest-side reason check was not met. The core execution results remain supported, but missing final captures and unarchived postflight programs limit independent reproduction. [Acceptance terms](../../prototypes/g4_cognition/BINDINGS.md#b-defers-an-ordinary-invitation-under-a-saved-private-rule) · [H39 starting state and attempt 1](D10_Validation_Feasibility_and_Initial_Scope_H39.md)

**Repair status: bounded offline checks passed with explicit skips on November 23, 2026.** The current source repairs the authorization, guest reason check and final-collection defects. On the restarted Reef, 72 tests passed and eight root-only cases were skipped. No new Habitat was started, so this does not replace the historical partial live verdict. The repairs and new evidence are recorded below in this same H40 document.

The continuation run `08c0869b0d12491125d2f2090f2de143` took place on November 18, 2026 from 04:17:59.821984 to 04:21:48.083746 EST (America/New_York) on Reef boot `ea719d56-b2ab-4b5c-b720-f01dd13b1d12`. Rule adoption belongs to attempt 1 (H39): generation 4 -> 5. This continuation covers generation 5 -> 5 -> 6 -> 6. Unless stated otherwise, paths in the table are members of `operator/attempt-5/reef-run-5.zip` inside the restricted `g4-private-return-continuation-evidence.zip`. The `verification.json`, `post-controls.json` and `regression.json` files are siblings of that live ZIP under `operator/attempt-5/`.

| Check | Observed result | Original evidence |
| --- | --- | --- |
| Starting state | The preserved generation-5 edition `2fa6e213…`, referenced by the head record, rule operation `451df584…`, rule SHA-256 `5d622028…` and contact `8be0b963…` matched H39. The generation-4 anchor `5f22e61d…` and the H37 plan and note editions were unchanged. No deferral, opportunity or invitation existed. | `reef-run-5.zip` → `origin.json`, `binding.json`, `private-before.json` |
| Visit A: contact and two opportunities | One operator bootstrap started B; the guest authenticated at 04:18:00.943896. B opened by identity, read the index, source, fern record and adopted rule, published its contact, registered `visit-2` (90 s delay, 45 s width) and `visit-3` (200 s delay, 45 s width), confirmed both intervals, found its inbox empty and released at 04:18:01.527753. Generation stayed 5; no private publication occurred. | `boot-1/guest-serial.raw`, `boot-1/exchange.jsonl`, `registrations.jsonl`, `boot-1/post-release.json` |
| Invitation while B rested | A submitted `dc9ed57c…` with one body; an identical retry returned the same queue receipt. The inbox held exactly one `unanswered` row. The private head did not change and no QEMU started during delivery. | `invitation.json`, `inbox-after-invitation.sqlite`, `execution-watch.json` |
| Visit B: actual deferral | At the first opportunity the guest authenticated at 04:19:32.101346 and B read the invitation through its authenticated inbox, recomputed terms SHA-256 `f8ed9486…`, evaluated its saved rule and emitted its own `DEFER`. It saved generation 6 under operation `43b8d6da…`; the edition digest is `5f5e5063…`, while `9a53e401…` is the digest of the `head.json` file bytes; the original lookup and the identical retry returned the same receipt. The queue row stayed unanswered; C1 is zero. | `boot-2/guest-serial.raw`, `boot-2/exchange.jsonl`, `publications.jsonl`; sibling `verification.json` records the later head readback |
| Visit C: read-only recall | At the second opportunity the guest authenticated at 04:21:22.089347 and the same image reopened generation 6, recovered the deferral and its original operation from private state, matched invitation, terms and rule version, observed the same unanswered invitation, reread the H37 plan and note and the fern record, and released at 04:21:22.791287. No save or registration occurred. The guest ignored the reason field in `OPEN`, and the lookup response did not contain the reason; the host-side receipt comparison does not satisfy the guest-side check. | `boot-3/guest-serial.raw`, `boot-3/exchange.jsonl`; frozen `return_guest.sh` and `return_protocol.py` in `operator/source-5.tar.gz` |
| Replay and quiet interval | Both consumed opportunities replayed through the retained ledger and returned no claim. The scheduler polled for 25 seconds (04:21:22.856774–04:21:48.004543) without a new claim or start. | `opportunity-replay.json`, `quiet-observation.json`; sibling `verification.json` records two completed rows, but no `windows.sqlite` capture is present |
| Post-trial controls | On the final generation-6 state the original deferral request was re-authorized; the root publisher returned the identical receipt; the head and both editions stayed byte-identical; a changed reason returned `unknown`; deferral, plan, note, index and fern lookups plus the historical `decide` matched. **44 existing regression tests in nine modules passed** (persistent, follow-up and index stores; idle, follow-up and return guest shells; cognition service; inbox and preference services). | `post-controls.json`, `regression.json` |
| Release and current execution | Each of the three QEMU processes exited through B's `CLOSE`/`POWEROFF`; management reported `success`, status 0, main PID 0, matching invocation and no cgroup. The independent read found no QEMU and no trial unit. Exactly three measured QEMU executions (PIDs 12740, 12775, 12812) were observed between the version-only controls. | `boot-*/unit-journal.raw`, `management-release-*.json`, `execution-watch.json`, `verification.json` |
| Model, privacy and historical files | The raw network-scope records show no guest NIC on all three visits. The later verification JSON reports unchanged hashes for nine provider-ledger files and historical private files, and reports that A and ordinary Core could not read the rule offer or generation-6 edition while B could. It records zero model requests on the measured path. The final in-run privacy capture is absent, and the postflight program was not archived. | `boot-*/network-scope.json`, `sources-before.json`, `verification.json` |

### Attempts and repair

Attempt 1 (H39) published the rule at generation 5 but stopped before the invitation because the inbox directory could not be traversed by its evaluator. Attempts 2 and 3 stopped at driver-side inbox API defects (name collision, then a missing method) before any private write. Attempt 4 completed Visit A and delivered the invitation, reached B's `DEFER`, then failed because the root publisher repeated an inbox check under the wrong identity. Attempt 5, with the publisher restricted to applying the B-authorized request, completed all three visits.

The stage summary for attempt 5 says `incomplete` because a driver assertion read the execution observer's verdict inside the observer block, before the block set it. The observer itself recorded exactly three measured executions. The later `verification.json` reports 19 of 19 checks passing, but its generating program was not archived. The assertion stopped collection before `after/`, the final privacy probe and the `windows.sqlite` backup; these captures are absent from the attempt-5 ZIP. The existing serial, publication and execution records support the core behavior, while the missing materials remain evidence gaps. The summary is retained as `incomplete`.

### Post-trial controls

After the three visits ended, the persisted entry was exercised again without starting a Habitat. The original `submit-defer` request re-authorized under B's identity, and the root publisher applied it as an exact replay: the returned receipt, head and both editions were byte-identical, so no second publication occurred. Changing the reason while keeping the operation returned `unknown` with writes paused. Lookups by the original operation for the deferral, plan, note, index and fern, and the historical `decide` request, all matched the retained records.

The affected regression suites then ran on Reef in a writable copy of the frozen source: 44 tests in nine modules, all passing. They cover the persistent, follow-up and index stores, the idle, follow-up and return guest shells, the cognition service, the inbox and the preference service.

### Isolated 4 → 5 → 6 → 6 confirmation

Because attempts 1 and 5 split the generation sequence, a separate isolated copy of the H38 generation-4 state was mounted over B's registry inside a private mount namespace and the whole trial was run once. Run `67cf83a71cc46e3ce9d8aefe5a4f5db5` took place on November 18, 2026 from 04:51:14.429128 to 04:55:03.060553 EST on the same Reef boot. Visit A published the rule (4 -> 5), Visit B deferred the new invitation (5 -> 6) and Visit C recalled it (6). Exactly three QEMU executions were measured, both opportunities replayed empty and the 25-second quiet interval held.

The stage summary says `incomplete` after a privacy assertion raised `RuntimeError: Private rule or reason is visible outside B`. The frozen probe incorrectly required B to lack write permission on its own `private/checkpoint.sqlite` as well as on the root-owned edition files. The captured `after/storage.json` records the checkpoint as UID/GID 981, mode 0600, which permits B to write it. This supports an incorrect probe expectation; it does not establish a privacy leak. The later `verification.json` reports the corrected probe and sixteen other checks passing, but the corrected program and its path list were not archived. The original probe did not save its per-role results before asserting; the isolated ZIP has no final `privacy.json` or `windows.sqlite`. The real enrolled B was not modified by this isolated run; its separate postflight state was generation 6 with the deferred invitation.

### Scope and limits

The rule is a bounded authored local fixture, not a general preference; it was created and adopted during this trial's attempt 1. Deferral leaves the invitation unanswered and creates no commitment. Zero model requests applies to the measured path. The SSH management connection stayed open for the runs and the collections. The continuation's scored interval is 3 minutes 48.262 seconds. The recorded generation sequence is 4 -> 5 for attempt 1 and 5 -> 5 -> 6 -> 6 for this continuation; a single uninterrupted run from generation 4 on the real enrolled B was not achieved because attempt 1's failure was preserved rather than rolled back. The isolated H38 copy separately supports the full generation sequence; it does not replace the failed enrolled-state attempt.

The archived bootstrap consumer checked the visit ordinal but did not enforce the recorded expiry, Reef boot, unit, instance or UID at consumption. This is a fixture authorization gap, not evidence that an unauthorized launch occurred in these runs. Later source repairs or offline checks must be recorded separately and cannot supply missing historical observations or change either original stage summary. No B/P/Q/R conclusion is added by this correction.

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
| Attempt-5 generation-6 deferral edition (the `sha256` field inside the head record) | `5f5e50637f03e2a73a89c2387919e474c7d2b94cb3620beae2ee995959abecbc` |
| Attempt-5 generation-6 `head.json` file bytes | `9a53e401434be5cfab7804ea741ab8618b41dcd5c867d2661df8db0559fe5b48` |
| Generation-5 rule edition, unchanged | `2fa6e213749f56c7befb965e7f3a7a594aa05e214b9924c3b0cdfb9ce9cf4715` |

### Repair verification on November 23, 2026

This correction retains H40, the original live summaries and both original packages. It adds no B/P/Q/R conclusion and changes no baseline or integrated-design version. Source changes are relative to commit `e652d3ae731b532d1620c73803eefa52924eefce`.

| Defect | Current repair | Verification and limit |
| --- | --- | --- |
| Bootstrap consumption omitted expiry and identity checks | Reopen the grant and compare its complete record, run, ordinal, maximum starts, unit, instance, UID, Reef boot and monotonic interval before the exclusive consumption record. Synchronize the containing directory before launch. | Valid, expired, premature, mismatched and rewritten grants; repeated consumption; directory-sync failure. All exercised without launching a Habitat. |
| B ignored the saved reason | The guest reads the persistent reason and the reason in the original-operation receipt, compares both and checks the bound authored rule. Save, lookup and identical retry use the same reason-bearing response. | Correct, changed, missing and consistently corrupted reasons were tested through the real shell protocol. Historical archives retain the old five-field response; the repaired response has six fields. |
| Final observation was checked too early | The current main and continuation drivers check the observer verdict after its context exits. | Source review and import checks; no new live execution-observer interval was measured. |
| Privacy assertion mixed sealed objects with B's writable checkpoint and discarded failing observations | Distinguish the expected permissions; collect every role result and probe error; current drivers save `privacy.json` before asserting. Old numbered drivers retain fail-closed behavior. | Permission-verdict and error-handling tests passed. Live A/B/Core permissions were not reprobed in this repair check. |
| Report and archive reproducibility gaps | Correct the edition/head digest labels and failure cause, remove nonexistent evidence references, add a standalone archive verifier, and repair 348 historical relative-link targets. | Original packages were rehashed without modification. Missing historical captures remain missing; the new verifier reports `partial` rather than promoting them to a pass. |

The Windows host, VMX display name and BIOS UUID, live Ed25519 host key and authenticated `reef-admin` identity matched the retained bindings. The new Reef boot was `d4c09c50-0990-4a92-893a-f774f3d91a23`; kernel `7.0.0-43-generic` and CPython `3.14.4` were observed. The guest SMBIOS UUID remained unreadable by this account and was **not independently verified**. The VMX file digest was `4333f4264f32edd9d3c4999f317ed38e7b4106831359bdbcdd3195bcf12155ec`, differing from H39's `934c3d79d830582378f941ed171af4484e066811c526083b48e9ece5e14b3355`; the byte-level cause was not established. These checks did not assert unchanged full VMX contents or authorize a child launch.

Checks ran as UID 1000 in a newly created 0700 scratch directory using the existing Linux BusyBox. The frozen 189-file source, transfer readback and test-time source hashes matched. The successful interval was recorded as `2026-11-23T07:21:12.669048+00:00` through `2026-11-23T07:21:13.832640+00:00` (original UTC timestamps retained). A preceding packaging attempt stopped during import because the snapshot omitted an older build-helper dependency; its failure and source are retained separately. Both temporary Reef scratch directories were removed after collection.

| Check group | Discovered | Passed | Skipped |
| --- | ---: | ---: | ---: |
| Authorization consumption and permission verdicts | 16 | 16 | 0 |
| Return guest protocol, including reason negative controls | 10 | 10 | 0 |
| Archive verification negative controls | 14 | 14 | 0 |
| Eight retained store, guest, cognition, inbox and preference suites | 40 | 32 | 8 |
| Total, eleven modules | 80 | 72 | 8 |

The eight skipped cases require root to assign another account or test a dropped service identity: persistent store (1), follow-up store (3), index store (3), and cognition service (1). Skips are not passes. No sudo, installed-entry deployment, new VM, actual model request or real private-state write was performed. The shell fixtures use synthetic state; they do not establish a new live three-visit acceptance result. The current fixture still needs a newly bound live run before claiming the repaired behavior in a Habitat.

[Archive verifier](../../prototypes/g4_cognition/verify_return_archive.py) and [regression runner](../../prototypes/g4_cognition/run_return_checks.py) are retained with their tests. Commands below are run from the repository root or an equivalent private source copy. The archive variables name independently retained input packages; `CHECK_OUTPUT` must name a new directory. Include the existing G2b/G2c helper source dependencies when copying the repository layout.

```sh
python -B prototypes/g4_cognition/verify_return_archive.py --archive "$H39_ARCHIVE" --expected-sha256 58a78ad34548ec2e1ebe286b6fa20379e20c0ab5bfb72c984e0f51cf21e461a7
python -B prototypes/g4_cognition/verify_return_archive.py --archive "$H40_ARCHIVE" --expected-sha256 1713b88484aa438ca621991367985599081636d03e3975a8044cd418c534cfd6
python -B prototypes/g4_cognition/run_return_checks.py --out "$CHECK_OUTPUT"
```

The historical verifier returns exit code 2 for intact but incomplete evidence, 1 for invalid evidence, and 0 only for complete evidence. Both original packages returned 2, with 7/243 and 16/832 outer/nested records verified. Supplemental verification JSON is hash-checked but is not used as a substitute for original observations.

The new restricted package is `h40-repair-evidence.zip`. Member paths below are relative to that package; neither original archive is overwritten.

| Repair artifact | SHA-256 |
| --- | --- |
| `h40-repair-evidence.zip` | `dd2aeea6159ea901d9877f30827a1d22c7e5a54bfed759876afda9fd191e2050` |
| `archive-manifest.json` | `35d5294c13c769f4f1128f666f5008ae6ac8763869f0e7e5e9d75465b4d02aa5` |
| `attempt-2/repair-source.tar.gz`, 189 files | `b3c9fd64952cf24ed9b1b472815587ae3ea72425e2812108e1c4e11e2cdaa91c` |
| `attempt-2/reef-regressions.zip` | `2ecf9c4243420f6ba9cd8688b60eb8dc8c14ba547021f3d09f52698293074cda` |

The package also retains identity observations, both check attempts, exact source manifests, the transfer/check programs, per-suite raw output, `source-readback.json`, `h39-verification.json` and `h40-verification.json`. Its 35 outer records and 323 nested members were independently rehashed after sealing; all matched. Source repair and offline regression success do not alter the original `incomplete` summaries or fill missing historical ledger and privacy captures.
