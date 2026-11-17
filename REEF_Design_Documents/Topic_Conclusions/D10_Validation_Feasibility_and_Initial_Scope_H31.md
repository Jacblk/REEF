# REEF | D10/H31 | B reviews a saved model suggestion across two Habitat boots

**Passed on Reef.** B reopened the candidate from its earlier DeepSeek call and checked its bytes against the original SHA-256. Its private plan recorded a decision to rest. B therefore deferred the suggestion and saved the pending review. At the next normal start it read the same decision, checked the plan again and recorded that the deferral still applied. After two identical rechecks the store contained one decision and zero tasks. Both Habitats exited normally. The measured model-request count for this review was zero.

## Basis and scope

The user authorized two normal B starts, private review of the existing candidate, preservation of progress and evidence collection. The operator issued two single-use opportunities for this trial. Each named B's UID, the Reef boot, the trial, one QEMU instance and its systemd unit. Each claim had to occur within 120 seconds of issuance. The H30 scheduler windows had already completed or been withdrawn. This stage used its own launch authority and B's original H30 private plan. Shared baseline H20 and integrated design H63 supplied the design basis. D02/H2 proposes separate evidence for a received suggestion, B's choice and the resulting persistent state. D03 assigns the plan to B. [D02/H2](D02_Cognition_Memory_and_the_Lightweight_Self_Model_H2.md) · [D03/H1](D03_Autonomy_Interests_and_Activity_Rhythms_H1.md) · [D10/H30](D10_Validation_Feasibility_and_Initial_Scope_H30.md)

The earlier positive T24 run sent one authorized request, received one completion and saved a candidate. That receipt recorded 24 input and 14 output tokens. Both earlier waiting cases retained their original operations. The review opened the B-owned positive checkpoint by the original operation, read the H30 plan and wrote a separate B-owned review database. Nine bound state files, the spent dispatch marker and the nine files in the provider ledger matched before and after review. [Earlier T24 measurements](../../prototypes/g4_cognition/RESULTS.md) · [Review bindings](../../prototypes/g4_cognition/BINDINGS.md)

## Observations

The trial ID was `37ba9120382e4f248488e66e5435fcf5`. Times below refer to November 17, 2026 in America/New_York (EST). Evidence paths in this section are relative to `t24/` inside the restricted live archive.

| Check | Reading and verdict | Evidence |
| --- | --- | --- |
| First authorized start | Grant claimed at 07:53:18.371651. QEMU PID 7806, guest boot `cfd54dcf-7148-4276-839f-0eef55554e91`. QMP and a process descriptor confirmed KVM. | `live/boot-1/opportunity.json`, `consumed.json` and `events.jsonl` in the same directory |
| Candidate and choice | At 07:53:19.103430 B requested the original operation's candidate. The guest hashed the decoded bytes, read B's private plan and prior rest decision, then issued `SAVE` at 07:53:19.178898. Its stored choice was `defer`, with progress `await-plan-change`, one decision and zero tasks. The original QEMU exited with status 0. | `live/boot-1/guest-serial.raw`, `live/boot-1/events.jsonl`, `live/boot-1/private-checkpoint.sqlite` |
| Second authorized start | A fresh grant was claimed at 07:53:19.490544. QEMU PID 7834, guest boot `dd15ddc0-2195-458d-bfd6-7d7843c77cca`. B requested the same bytes by the same operation and read the first boot's progress. | `live/boot-2/consumed.json`, `live/boot-2/guest-serial.raw`, `live/boot-2/events.jsonl` |
| Resume and replay | B issued `RECHECK` at 07:53:20.341283 and repeated it at 07:53:20.416300. Both returned `plan-rechecked-still-deferred`, one decision and zero tasks. PID 7834 exited with status 0. Both units and cgroups were gone. The separate postflight at 07:53:20.860066 reopened the original review database and matched the final snapshot. | `live/boot-2/post-release.json`, `live/boot-2/private-checkpoint.sqlite`, `live/execution-watch.json`, `separate-postflight.json` |
| Model requests | Neither guest serial transcript contains `ASK`. The gateway had no inherited sockets, no credential and only loopback routes. Each guest used a separate network namespace and no NIC. The opening UDP calibration produced 1 packet and 51 bytes in each direction and four Python IP socket events. All three counters held through both releases. The closing calibration brought the totals to 2 packets, 102 bytes in each direction and eight events. New model requests on this path: **0**. | `live/gateway-network.json`, `live/scored-start.json`, `live/released-1.json`, `live/released-2.json`, `live/scored-end.json`, `live/closing-control-end.json`, `live/provider-after.json` |

## Decisions, proposals and limits

No new design decision or B/P/Q/R entry was confirmed. The bound guest rule made the choice from the returned suggestion and B's private state. The operator supplied the opportunities and collected evidence. The guest supplied the disposition. The rules for external-action suggestions, rest and matching a bounded plan are inspectable in the frozen image source. [Guest rule](../../prototypes/g4_cognition/review_guest.sh) · [Private store](../../prototypes/g4_cognition/review_store.py) · [Normal Habitat runner](../../prototypes/g4_cognition/review_stage.py)

The live outcome was deferral. Fifty isolated controls passed on Reef before the two starts. Six review controls included all three choices, rejection of an altered candidate, and an adopted observation retaining exactly one task under replay. No physical observation, recurring schedule or external commitment was created. Behaviour after a change to the bound plan, open-ended reasoning and recovery across a Reef reboot remain open. Egress observations cover the two Habitats and their gateway. Provider-wide billing was outside this trial. No conflict with the cited design was observed in this scope. [Review controls](../../prototypes/g4_cognition/test_review_guest.py)

## Restricted evidence

The operator verified the earlier positive-call and H30 packages before running this trial. The private worker read the original sources under B's actual UID. A and ordinary Core lacked read and write access to the new private state. The independent verifier decoded the guest frames, matched the candidate to the original provider response, reopened both SQLite snapshots and compared the last one with the separate postflight. The private package retains the two serial logs, exact source and candidate bytes, raw counters, grant claims and UTC offsets on the recorded wall times.

| Artifact | SHA-256 |
| --- | --- |
| Operator package `g4-t24-review-evidence.zip`, 406,328 bytes | `2420e31471f5d168b71dd962fd23e26c8a7e4284898688e426bcdb070b36a4e1` |
| Operator `archive-manifest.json` | `f600a57e9f9defa5c4411eee0dce20e8b3c16777d6174f7008695ebe391d34d0` |
| Original candidate bytes | `c15c69c811b6d8fc3d5ee505928932efb6ba0dacd5543e8b077d52c1c5f31695` |
| Original H30 private plan database | `3a2eaffbdf1c798fca37e1cdc158e108ac2e066da6bf02dc124428401164390f` |
| First review checkpoint | `5179e12b181cb9a5d94772ca14f4c131dee035816928e19430f8e1970595b539` |
| Second review checkpoint | `ab8dc1c6a9ea1e1a347c5d0c2e1c1c2be91f36bf153679b2ecc0bc70007b6e7c` |
| Frozen live sources, `operator/source-2.zip` | `dd8312f9458383f6d58243db847d9cb2e3da4c5b126c326f1318ef1bba2bf65a` |
| Reef readings, `operator/reef-run-2.zip` | `d3a7f5a10aed1fb7476b1972eaebb2784bd60bcdd4792adc5cbf970bc7a1504e` |
| Reef live manifest, `t24/live/evidence-manifest.json` | `9974211d7f912962582a16336d95b652da2436d199ccf4953c6b9d73496ab4c8` |
| Independent readback, `operator/independent-review.json` | `c5236a403ce913f644043548fa7e8e6918f4324cb08bc0ae136ee8bca40ab30d` |

Two local login attempts ended before authentication. The first authenticated preflight verified the source material but exited while recording its final timestamp because the Python imports reused a name. The package retains its status and stderr. The corrected packet repeated the full preflight and recorded success before either Habitat launched. The operator reopened all 58 outer members and all 156 members of the five enclosed ZIPs. Guide H69 and register H69 index this evidence package.
