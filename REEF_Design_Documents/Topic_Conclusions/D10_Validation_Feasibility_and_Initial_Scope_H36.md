# REEF | D10/H36 | A second private activity through B's persistent entry

**Passed on Reef.** B opened its existing private state, chose to index a sealed three-page text and published one index. After its first save receipt was withheld, an original-operation lookup and an identical retry returned the same receipt. A second normal Habitat reopened generation 2 by identity. It read the index, both fern measurements and the earlier decision to rest. [Acceptance terms](../../prototypes/g4_cognition/BINDINGS.md#a-second-activity-through-bs-persistent-private-entry) · [H35 handoff](D10_Validation_Feasibility_and_Initial_Scope_H35.md)

Run `654c45f667bd4405b98c194473794746` took place on November 17, 2026. Times below use America/New_York (EST). Raw paths in the following table start at `t24/` inside `operator/reef-run-6.zip` in the restricted operator package.

| Check | Observation | Raw evidence |
| --- | --- | --- |
| Starting state and admission | Read-only preflight matched the H35 database and all three installed worker files to the original archive. The install extended the existing entry, retained its generation-1 head and admitted the 227-byte text as a separate read-only input. Before launch there were zero published editions. | `h35-live-origin.json`, `install-page-input.stdout`, `live/before/`, `live/offer.json`, `live/sealed-source.txt` |
| B reads and chooses | Reef claimed the first single-use opportunity at 21:50:57.077116. B's KVM guest (QEMU PID 5767, UID 981) sent bare `OPEN`, received the original text, verified its digest and derived the entries in the guest. At 21:50:58.183114 the guest chose to index the text. | `live/boot-1/opportunity.json`, `live/boot-1/consumed.json`, `live/boot-1/events.jsonl`, `live/boot-1/guest-serial.raw` |
| Lost save receipt | B sent its first save at 21:50:58.186816. The publisher finished at 21:50:58.221798 and the gateway withheld the receipt. B observed the timeout at 21:51:00.199133. Its lookup by operation `34420914776ad17409c061f3cc24c3f8` and its byte-identical save retry received the same receipt at 21:51:00.234833 and 21:51:00.283528. The protected head advanced once. | `live/publications.jsonl`, `live/boot-1/exchange.jsonl`, `live/after-save/`, `live/boot-1/storage.json` |
| Independent return | The first guest exited at 21:51:00.388813. A different opportunity was claimed at 21:51:00.468070. The second KVM guest (PID 5795, UID 981) issued bare `OPEN`. It used the returned identifiers to read the source, the original fern record and the saved index. It issued zero saves and exited at 21:51:01.500529. Both units and cgroups were absent after release. | `live/boot-2/consumed.json`, `live/boot-2/guest-serial.raw`, `live/boot-2/events.jsonl`, `live/boot-2/post-release.json`, `live/execution-watch.json`, `live/summary.json` |
| Persistence and privacy | The four storage captures recorded generations **1, 2, 2, 2**. The first save created one edition. Its bytes, inode and modification time, and those of the new head, were identical after retry and after the second release. The historical SQLite bytes and both historical rows survived. Of the A, B and ordinary Core accounts, only B could read the sealed resources. All three lacked direct write access to them. The authenticated B request went through the scoped publisher. | `live/before/storage.json`, `live/after-save/storage.json`, `live/boot-1/storage.json`, `live/boot-2/storage.json`, `live/private-workers.jsonl`, `live/privacy-before.json`, `live/privacy-after.json` |
| Model requests | Both QEMU processes had no guest NIC. Positive controls advanced the gateway counters on either side of the scored interval. Throughout both boots the gateway held at 51 bytes and one packet per direction, and all nine prior provider-ledger files retained their hashes. **Zero new model requests on the observed path.** | `live/boot-1/network-scope.json`, `live/boot-2/network-scope.json`, `live/gateway-network.json`, `live/scored-start.json`, `live/scored-end.json`, `live/sources-before.json`, `live/sources-after.json` |

### Recovered contents

| Page | Heading derived from the sealed text and read back in the second guest |
| --- | --- |
| 1 | The Brass Dial |
| 2 | The Ferry Bell |
| 3 | The Paper Bridge |

An independent parser on the operator machine numbered the page blocks and read their headings. All three entries matched the guest's submitted payload and the saved edition. Both guests also read the earlier **9 mm** and **13 mm** measurements and **rest** with no follow-up. The fern activity is closed as an experimental case and retained as a regression. The original H35 verifier reproduced its archived result over all 31 evidence entries. [Sealed fixture text](../../prototypes/g4_cognition/index_pages.txt) · [Independent verifier](../../prototypes/g4_cognition/verify_index.py)

### Controls and limits

Two installation prechecks stopped before changing the entry or issuing an opportunity. In packet 3 the B account could traverse the temporary test directory but Python could not enumerate its modules. The fixture granted B's group read and traversal there. In packet 4 the stock BusyBox paragraph parser counted an empty third field on the final page and selected defer for the valid input. Packet 5 records all eight physical line lengths and the extra field. The revised parser uses physical lines. The original text and its hash stayed fixed. Before installation, the final packet passed 91 isolated checks plus two stock-BusyBox controls under B's UID, covering both the index and defer choices. The two scored KVM boots exercised the index choice and its recall. The restricted package retains the prechecks and diagnostic records.

This run covers one bounded second activity on the running Reef VM. Both starts used fresh operator-granted opportunities, the same authenticated private entry command and the same guest image for the two boots. The installed worker and guest client were extended for page indexing. B's choice followed a local rule over page structure, unique headings and text length. Management SSH stayed connected. Recovery after physical power loss, rollback of the protected head together with the edition, and handling arbitrary activities remain open. [Guest rule](../../prototypes/g4_cognition/index_guest.sh) · [Protected publication](../../prototypes/g4_cognition/index_store.py) · [Two-boot driver](../../prototypes/g4_cognition/index_stage.py)

### Archive and readback

The operator verified 20 guest-originated frames against raw serial bytes and all 54 entries in the live manifest. The final package readback covered 77 outer members and all 483 members of 12 nested ZIPs. The restricted manifest records each member's size and SHA-256. The separate Reef postflight found no running QEMU process, the generation-2 head and matching hashes for the 12 historical durable files and nine provider-ledger files.

| Artifact | SHA-256 |
| --- | --- |
| Restricted operator package `g4-private-page-index-evidence.zip`, 1,133,983 bytes | `1cd7c6d21a5f4d4545d5eb1016d3bc793f2d215feb278e73d1970a4387b3b0f8` |
| Operator `archive-manifest.json` | `496ac9ef4243c8f2e9896539b604007e105c5204d108e389779f7609de0502b8` |
| Frozen terms `operator/accepted-design.txt` | `daf68c2b070412ff7dead7a9f01ef4506c29f14459870fc97b394a26c05c78c1` |
| Sealed pages `operator/sealed-pages.txt` | `a66048db0ff8df2c4a7a1789cbbe66e7ae88bea545d4ba38a763c83d407a63a7` |
| Frozen trial source `operator/source-6.zip` | `587890f6838e52303ea8235ab3fd19fb9f2c0bb5b07282831b1bf8abb869b2c2` |
| Reef raw readback `operator/reef-run-6.zip` | `5f69278a7e4c73f7a568844aed81aaed3b2d508235c383fd7d28802ec6b3b924` |
| `t24/live/evidence-manifest.json` inside the Reef readback | `97ccf6571ee9a8a66e0df6df5be07b260d6bdd4fdece824730681e38757085a3` |
| Independent reconstruction `operator/independent-index.json` | `9a9330833993964b07e7a8a7dbb236a87a514c98047b2b9e65527efd1c147b6a` |
| Generation-2 edition | `da94debdab3c21bb804123d579040384b7eb9f77b31567df7baba0fed31ed11d` |
| Historical fern database in all four captures | `45ff35f0fb37af935946c6bb4bdad57f9764210335e5fc883ad62f018e8b75fb` |
