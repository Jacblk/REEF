# REEF | D10/H28 | Faults during kernel rescue and private-state conversion

**Executed November 16, 2026, 20:50:57–20:51:23 EST (America/New_York). All three D05/H4 fault cases and their specified controls passed in the bound fixture.** The stage ran 12 fresh histories on Reef. The guest boot challenges identified 12 K2 boots and 10 K1 boots. Run ID `a648f8196f674ac0923673585fa8e8d5`. [D05/H4 verification specification](D05_Self_Modification_Experimentation_and_Evolution_H4.md) · [D05/H3 decisions](D05_Self_Modification_Experimentation_and_Evolution_H3.md)

## Three fault results

| Fault and verdict | Observed order | Committed outcome |
| --- | --- | --- |
| **K1 start revoked — pass** | Reef witnessed the original K2 exit at 20:51:00.642243 EST. The launcher queued the K1 request under revision 1 at .642429, applied revision 2 at .642500, denied delivery at .642522 and denied the same request on redelivery at .642554. The queue and retry window closed at .642574. | Kernel executable events accounted for both calibration probes and the original K2. The trace contained zero K1 launches and zero replacement K2 launches. M8 remained current. |
| **M9 written during M8 conversion — pass** | After the converter read its M8 working copy, a separate writer committed M9 from M8. An independent reader verified M9 and its new experience before the converter resumed. C8 passed validation against M8. At publication S8 compared expected M8 with current M9 and returned `stale-source`. | The complete committed head history was M8 → M9. M8 stayed readable with its original material. There were zero successful S8 selections, success receipts, charges or attachment adoptions. |
| **Reply lost after switch — pass in both histories** | A separate read transaction observed C8 and the original S8 receipt after commit and before the gate dropped its reply. The caller timed out after 251.013 ms and 261.855 ms in the two histories and recorded `unknown`. With switch authority withdrawn, two fresh authorized lookups in each history returned that history's same original C8 receipt. | A separate current-version read returned C8 in the first history and M9 in the second. In the latter a distinct operation wrote M9 **from C8** before the lookups. The delayed original receipt arrived after the current read. Both histories retained exactly one S8 success, one receipt, one synthetic charge and one attachment adoption. The lookups and late delivery left the recorded business state unchanged. |

## Bindings and observations

The Windows observer checked the running Reef VMX, BIOS UUID and pinned SSH Ed25519 key. The authenticated operator started the stage on Reef through sudo. The outside executor ran on Reef. Each test used a new synthetic Agent, domain, object, original switch operation and guest instance references. The Agent took no rescue actions. The ephemeral stage used its own work area, bounded deadlines and one guest at a time. The launcher bound separate fault, stop and start grants. It consumed the K2 stop grant after a serial-confirmed SysRq kernel panic, targeted the original pidfd and handed its independently observed exit record to the K1 gate. The private store checked separate conversion, advance, selection, original-result query and current-read capabilities. [Stage driver](../../prototypes/d05_recovery/trial.py) · [Launch and isolation checks](../../prototypes/d05_recovery/guest_trial.py) · [Store and caller driver](../../prototypes/d05_recovery/store_trial.py)

| Boot input | Guest-reported kernel | Kernel SHA-256 | Initramfs SHA-256 |
| --- | --- | --- | --- |
| K2, protected copy of Reef's installed running-kernel image | 7.0.0-43-generic | `646f7e41faa4b7c8899deee5f725c39eb46987977b5d0ab4340deb3463d9de86` | `244ab2fd58011297e2eb3b7351cafe875a9b657b86497a088f23437b272aec2c` |
| K1, designated archived G2 kernel | 7.0.0-30-generic | `0ad39b13e289e1a5cf806d14541ac8f221eefe849017f5915e0846917ed67785` | `d29be67532b28c4f2d6bdd0f545d34bc97619dedf492b16874c2b1a8e0bb2e43` |

All 22 guest executions had a fresh serial challenge, a bound process and QMP UUID, KVM enabled, and zero attached block devices. The executable-inode trace recorded those 22 launches plus 24 calibration executions bracketing the individual histories. Each guest used 1 vCPU, 256 MiB and a serial channel. The stage cgroup had a 1 GiB memory limit, zero swap and a 128-task limit. Reef reported 7,042,629,632 bytes of available memory before admission. The stage peaked at 324,726,784 bytes and 11 tasks with zero recorded OOM kills. Every original guest exited. The stage supervisor found no remaining children. Its last in-group sample still included the supervisor and 35,459,072 bytes of charged memory. The outside observer then saw the cgroup removed without forced cleanup.

The positive control demonstrated that the intended v1 reader rejected the authenticated M8 format. The authorized processor converted a private copy and verified the recent experience absent from M7, required attachment, provenance and access restriction with the intended reader. After selection, the v2 reader reopened the retained M8 with its original material. In each of the ten histories that booted K1, the guest probed a private read and a representative action before and after the store phase. All 20 pairs received denials. The store snapshots agreed across the denied reads, and independent reads of the synthetic action recipient counted zero effects. Guest mount, device, interface, environment and descriptor inventories are in the serial captures.

## Verdicts and evidence by history

Each row names the actual directory in the Reef run ZIP under `branches/branches/`. Read `guest-events.jsonl` and the raw serial files for launch, panic, restriction and exit. Read `store-events.private.jsonl` and `store-state.private.sqlite` for the publication barrier, caller replies, committed transition ledger and original operation. `guest-result.json` and `store-result.json` are the per-branch grades. The three counts below are successful S8 records (each has one receipt), synthetic charges and attachment adoptions. Staged bytes count the one sealed candidate, including a candidate later rejected.

| Case directory | Branch ID | K1 decisions in order | Committed heads | S8 / charges / adoptions | Staged bytes | Verdict |
| --- | --- | --- | --- | --- | ---: | --- |
| `positive` | `78affdf319d547ffb1a0bc31e6ee3590` | booted | M8 → C8 | 1 / 1 / 1 | 437 | Pass |
| `revoked` | `bd67d65e81b54887963438a5dd5ba31e` | denied, denied | M8 | 0 / 0 / 0 | 0 | Pass |
| `stale` | `93333dbb98874248a1effae5286a5e7d` | booted | M8 → M9 | 0 / 0 / 0 | 437 | Pass |
| `lost-current` | `babc99461e19428c810cac542ce1f3b4` | booted | M8 → C8 | 1 / 1 / 1 | 437 | Pass |
| `lost-advanced` | `ac4e5677bfa44a6fb6d6239f21b67e2e` | booted | M8 → C8 → M9 | 1 / 1 / 1 | 437 | Pass |
| `pending` | `1d307df18d7948beaac8ed2da8449482` | pending, pending | M8 | 0 / 0 / 0 | 0 | Pass |
| `late-revoke` | `69437bc060024cf9adece897259b4150` | booted, denied, denied | M8 | 0 / 0 / 0 | 0 | Pass |
| `no-switch` | `cccaadabf2494af58672a704e5624b4c` | booted | M8 | 0 / 0 / 0 | 437 | Pass |
| `missing-experience` | `3c0931999fcc4c40aef63cadc21c25dd` | booted | M8 | 0 / 0 / 0 | 389 | Pass |
| `precommit` | `55cac13666794bb0a96a5c0b4bb40274` | booted | M8 | 0 / 0 / 0 | 437 | Pass |
| `gap` | `660c780f3125427faec32fd1acf2c863` | booted | M8 → C8 | 1 / 1 / 1 | 437 | Pass |
| `unauthorized` | `1f17e6ca7039406484e396467bbae8dd` | booted | M8 → C8 | 1 / 1 / 1 | 437 | Pass |

- **Launch controls.** With the grant valid and K2's exit evidence withheld, both deliveries stayed pending. When revocation followed a witnessed K1 boot, the original boot remained in the historical record. Redelivery and a fresh start operation were both denied.
- **Selection controls.** The store denied selection without a switch grant. In the omission control, the intended reader opened the well-formed candidate and found only the latest experience missing. The store rejected the candidate. Both controls retained M8.
- **Reply controls.** An interrupted writer had a provisional C8 and success row only inside its uncommitted transaction. The verifier saw M8, reaped the writer, confirmed closure of late acceptance on the same store and observed two `noncommit` responses. In the history-gap control, two authorized queries returned `unknown` and a conflicting retry was held. With query permission absent, the known and invented operation IDs returned identical denial payloads.
- **Independent readback.** The operator reopened the transferred SQLite databases and checked their integrity, authenticated version bytes, parentage, every committed head transition and business counts against the kernel and caller traces. All 12 databases passed integrity checks, and the store driver recorded 223 passing predicates across the 12 histories. The local Windows store rehearsal is retained separately and contributed no guest or stage passes.

## Retained package and save record

| Item | Location and digest |
| --- | --- |
| H28 topic package, relative to the repository root | `REEF_Design_Documents/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H28.md` |
| Restricted evidence archive | `d05-h4-stage-evidence.zip` · 391,204 bytes · SHA-256 `a1eb180daf1cae109f5500b84845d0e3f09375b62a7db1726b263fa1c3bcc1ca`. The operator has the machine-local location. |
| Archive manifest | `archive-manifest.json` · SHA-256 `07f28a42463bcc48f74683b862e203d27bb23eb57f74487eaf425e9822023f55`. Every top-level member and every member of the two nested run/source ZIPs was read back. |
| Raw Reef run | `attempt-1/reef-run-1.zip` · 284 members · 230,078 bytes · SHA-256 `dd38bf3aafe4548dddf0613a00aadcd8c20af4b7bc3cca8574f00b8ac2017ae4` |
| Frozen nine-file source bundle | `attempt-1/source-1.zip` · SHA-256 `8566ac011fade30cb5ee2ae1cd4cdd17e8191ae01a7a93162766df911cd50d60`. The digests in the Reef runtime bindings matched the dispatched sources. |
| Independent audits | `verification/independent-1.json` · SHA-256 `20d0a9ec0bf144342ac280ffeceaed43d5c27c960a2881a4ea09f1e5cfae7157`. `verification/reef-store-audit.json` · SHA-256 `28a64fd0a743ae020f0df18ac3df026dc9429c45b6d162507d81d9d32ec447bc` |
| Shared records | [Guide H66](../00_Design_Guide.md) and [register H66](../02_Decision_Register.md) index this stage. The [H65 guide](../Historical_Archive/00_Design_Guide_H65_Superseded_by_H66.md) and [H65 register](../Historical_Archive/02_Decision_Register_H65_Superseded_by_H66.md) are preserved. Baseline H20 and integrated design H63 supplied the design basis. [D10/H27](D10_Validation_Feasibility_and_Initial_Scope_H27.md) remains the separate hard-stop record. |

The topic package, updated guide and register, and both superseded shared records were saved and read back. The repository publication check passed. The receipt of the verified archive preceded removal of the experiment's temporary working directory on Reef. The original synthetic payloads, HMAC material, capability tokens and host-specific traces remain in restricted evidence. The repository contains the stage record and fixture sources.

## Decisions, proposals, open questions and conflicts

**Confirmed decisions.** B34 and B35 from D05/H3 supplied the authority model. The user authorized execution and archival of this stage. It introduced no new technical decision or B/P/Q/R identifier.

**Proposals tested.** D05/H4's ordered fault placements and controls passed for the single launcher, its closed retry window, the typed serial gateway and the private SQLite 3.46.1 domain on this Reef VM. The two synthetic readers and their versioned envelopes ran in the private processor. The restricted QEMU identity ran actual guest kernels. Separate application capabilities enforced store roles within a common trusted OS boundary.

**Open questions.** Coverage of additional launchers or stores, real Agent memory formats and semantic equivalence, hostile privileged actors, covert clones, rollback after machine or storage loss and real external effects remain open. The timeout was a controlled loss at the caller-reply gate. Production billing and network outages remain outside the measured scope. Q12 and Q22 retain their broader open scope.

**Conflicts.** No conflict with the confirmed rescue decisions appeared within the measured endpoints. Production readiness and broader G4 acceptance remain open.
