# REEF | D10/H37 | B schedules a return to its private reading

**Passed on Reef.** B reopened the H36 index by identity, chose a page, saved its reason and registered one opportunity to return. After the first Habitat released, the trial driver exited and Windows management SSH disconnected. Reef claimed B's opportunity once. The second Habitat reopened the same private entry, read the chosen page and saved a matching quotation. [Acceptance terms](../../prototypes/g4_cognition/BINDINGS.md#b-chooses-whether-to-return-to-a-page) · [H36 starting state](D10_Validation_Feasibility_and_Initial_Scope_H36.md)

Run `fa07039093e342099b576c8ce4f3f7e7` took place on November 17, 2026. Wall-clock times below use America/New_York (EST). Relative paths in the table start at `t24/live/` inside `operator/reef-run-5.zip`, except where an operator file is named.

| Acceptance check | Observation | Evidence |
| --- | --- | --- |
| Open the original state | Reef matched the H36 generation-2 edition, historical database, sealed text and installed worker files before extending the entry. Both KVM guests received the same image and opened by B's identity. Their opening requests supplied no task, page or checkpoint. | `operator/reef-run-1.zip` → `t24/h36-live-origin.json`, `before/`, `binding.json`, both `boot-*/guest-serial.raw` |
| Choose and register | With the single operator-granted start, B chose page 1, *The Brass Dial*. B recorded “Review one short indexed heading within my reading budget.” Publishing the plan advanced generation 2 to 3. At 22:10:05.590451 the registration record showed one pending window with a 120-second delay and a 60-second claim interval. B released the Habitat at 22:10:05.724869. | `boot-1/events.jsonl`, `boot-1/registrations.jsonl`, `publications.jsonl`, `after-plan/`, `released-1.json` |
| Return once with management disconnected | Reef witnessed the original driver exit. Windows recorded SSH exit at 22:10:05.881875. The Reef observer recorded 1,343 samples with a maximum gap of 103.259 ms. Its scheduler claimed the window 61.389 ms after its due time. A second KVM process started with a new boot identity. Duplicate claim and post-completion replay yielded no further claim. | `ssh/offline.json`, `ssh/final.json`, `due-claim.json`, `boot-2/consumed.json`, `completion-replay.json`, `operator/transport-readback.json` |
| Read the page and save one note | B recovered its plan by identity and checked the indexed heading against the sealed source. Its note records page 1 and the exact sentence “The keeper marked the noon reading in a pocket notebook.” It also binds the source digest and original index, plan and window operations. Publication advanced generation 3 to 4. The second Habitat released at 22:12:06.950428. | `sealed-source.txt`, `boot-2/guest-serial.raw`, `after-note/note-edition.json`, `released-2.json` |
| Query and replay | The plan and note operations each returned their initial save receipt. Lookup by original operation and identical save retry returned that receipt. Five storage captures, taken before launch, after plan publication, after first release, after note publication and after second release, showed **2, 3, 3, 4, 4**. Two new editions were published in total. A fresh B worker opened generation 4 after the second guest exited. | Both `boot-*/exchange.jsonl`, `publications.jsonl`, five `storage.json` captures, `t24/separate-postflight.json` at the packet root |
| Retain earlier work and bound model use | The original three-page index receipt, both fern measurements (9 mm and 13 mm) and the earlier rest decision survived. Neither guest had a NIC. Positive controls exercised the observed gateway on either side of the scored interval. Its counters stayed at 51 bytes and one packet in each direction during scoring. Nine provider-ledger files retained their digests. The measured path added **zero model requests**. | `private-workers.jsonl`, `boot-2/exchange.jsonl`, both `boot-*/network-scope.json`, `gateway-network.json`, `sources-before.json`, `sources-after.json` |

### Operations and limits

The H36 index operation was `34420914776ad17409c061f3cc24c3f8`. The H37 plan operation was `0c207cf3e6784328a5d5739d0cf086a3`, the guest-issued window was `3ee4d0d7dcfa4c46840a24da4a8d9e7a`, and the note operation was `ef173e90e70b45fc8bf6fab8b645b70e`. The two guests had distinct boot IDs, QEMU PIDs, unit invocations and opportunities. The operator's next connection followed the authenticated seal notice received through the local VMware VMX log at 22:12:07.301461.

B chose with a deterministic rule over the available headings. The live path covered review and return. Three stock-BusyBox controls exercised the original page selection, a different page selection and rest with zero registrations. The run also passed 99 isolated checks. H37 tested successful save, lookup and retry. H36 provides the separate withheld-receipt observation. Generation 4 was read back through a fresh B worker after release. A third normal Habitat opening that generation, open-ended choice and physical power-loss recovery remain untested here. [Guest policy](../../prototypes/g4_cognition/followup_guest.sh) · [Reef scheduler and driver](../../prototypes/g4_cognition/followup_stage.py) · [Independent verifier](../../prototypes/g4_cognition/verify_followup.py)

### Archive and readback

The restricted operator archive contains six transfer pairs. Readback verified all 90 outer members, including the archive manifest, and all 320 members of 12 nested ZIPs. The independent verifier reconstructed both boots from the 78 live evidence entries, including 27 guest frames. A separate postflight compared 12 historical durable files and nine provider-ledger files. The cleanup receipt in `operator/reef-run-6.zip` confirms removal of this run's staging area after verification. Reproducing H36 requires its verifier and worker files from its own frozen source packet. That replay matched the original result over all 54 H36 live evidence entries (`operator/prior-regression.json`).

| Artifact | SHA-256 |
| --- | --- |
| Restricted operator package `g4-private-followup-evidence.zip`, 907,817 bytes | `e20a8613080f284ae9eb4ef109dae590468690237653994d54adc53b8aa4f4a1` |
| Operator `archive-manifest.json` | `ba2824442f2e3b0a43a8c339f9034196812d213b5a7ad5c497ecda1e990a4c16` |
| Frozen terms `operator/accepted-design.txt` | `0be61247084b66bd70c87c3a99c77d4f7b252539e746364f1257d0a60eef3fb8` |
| Frozen trial source `operator/source-4.zip` | `adf421a1d146b0cf0c95a2f4cb4836338cfe6cec431d993996c9b82e045b2b62` |
| Reef readback `operator/reef-run-5.zip` | `5d74c55f2cd3e8221ebaec822d82a6b53a8b22abb70f48cc79fc6c56ebf1aa5f` |
| `t24/live/evidence-manifest.json` inside the Reef readback | `32c0706f067bb24de331e745832d666898151786661ddcd56e056f6ba4d7d17e` |
| Independent reconstruction `operator/independent-followup.json` | `66971847aa2b2552a7c6771837933faf105b4d166fdf2c618194ede323fb25f7` |
| Sealed source text | `a66048db0ff8df2c4a7a1789cbbe66e7ae88bea545d4ba38a763c83d407a63a7` |
| Generation-3 plan edition | `7b40ea091d8477d143ec45830473c9ada712744d1852c097166d14572fc1b8a6` |
| Generation-4 note edition | `5f22e61da2aa60406a570c50d919bcad5968150759cc1d13a45c532479df2f39` |
