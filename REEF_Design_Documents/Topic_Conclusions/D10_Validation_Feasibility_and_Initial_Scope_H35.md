# REEF | D10/H35 | B returns through its persistent private entry

**Both branches passed on Reef.** One fresh KVM Habitat opened B's enrolled state without receiving a checkpoint path, digest or task number. B recovered its completed observation and existing rest decision. On an isolated working copy missing that decision, four successive B processes returned `unknown` and held related writes. [Frozen acceptance terms and operating requirements](../../prototypes/g4_cognition/BINDINGS.md#returning-to-bs-persistent-private-state) · [H34 handoff](D10_Validation_Feasibility_and_Initial_Scope_H34.md)

Run `92b1a13124ef4d099fbc0776d5cadd65` took place on November 17, 2026. Times below use America/New_York (EST). Evidence paths in the table are relative to `t24/` inside `operator/reef-run-3.zip` in the restricted package.

| Check | Observation | Raw evidence |
| --- | --- | --- |
| Enroll the previous release | Independent readback covered all 46 outer and 130 nested H34 archive members. The retained H34 database on Reef matched the archived bytes and rows. A separate install process created B's private working copy, a root-owned generation-1 record binding its full SHA-256 to B, and a persistent worker with two dependencies. B's account owned the private directory (0700) and database (0600). | `h34-private-origin.json`, `install-persistent-state.stdout`, `live/registry-head.json`, `live/privacy-before.json` |
| Return through the normal entry | Reef consumed one new opportunity at 18:29:24.001486. The observer saw one B QEMU (PID 2689, UID 981). QMP and its descriptors confirmed KVM. The new guest authenticated and issued bare `OPEN` at 18:29:25.106458. It then used the returned operation for two result lookups and two decision reads. The normal worker received its installed entry command with no selector argument. | `live/boot-1/opportunity.json`, `live/boot-1/consumed.json`, `live/execution-watch.json`, `live/private-workers.jsonl`, `live/boot-1/events.jsonl`, `live/boot-1/guest-serial.raw` |
| Recover and release | Both lookups returned the same H32 plan revision, completed operation and specimen result (9 mm and 13 mm). Both decision replies reported rest with no follow-up. The guest sent zero disposition write requests. After normal exit the unit and cgroup disappeared. A separate B process reopened the installed entry after the trial runtime directory had been removed. The enrolled and final SQLite bytes matched H34, with one completion and one disposition. | `live/boot-1/exchange.jsonl`, `live/before/private-checkpoint.sqlite`, `live/boot-1/private-checkpoint.sqlite`, `live/boot-1/post-release.json`, `separate-postflight.json`, `after-teardown-open.json` |
| Offer an isolated old working copy | The isolated entry opened successfully before substitution. On that copy alone the fixture removed one rest row, retaining the same completion and independent head. B could read the resulting database, and SQLite integrity returned `ok`. Processes 2678, 2679, 2680 and 2681 performed open, decide, open and decide respectively. Every reply was `unknown` with `writes_paused=true`. The copy's bytes matched before and after all four requests and the disposition count stayed zero. | `live/stale/control.json`, `live/stale/old-before.sqlite`, `live/stale/old-after.sqlite`, `live/registry-head.json` |
| Count model requests | QEMU had no NIC. The scoped gateway counters held at 51 bytes and one packet per direction during the scored interval. Both positive controls advanced the counters. Nine provider-ledger files retained their digests. New model requests on the observed path totaled zero. | `live/boot-1/network-scope.json`, `live/gateway-network.json`, `live/scored-start.json`, `live/scored-end.json`, `live/opening-control-end.json`, `live/closing-control-end.json`, `live/sources-after.json` |

## Coverage

The worker serves one already-completed, already-decided private record. Enrollment designated the verified H34 release once. Later reads used B's installed entry on the running Reef host. The old-copy branch reconstructed the logical state before the rest decision and preserved the trusted head. The observed hold applies to requests through that entry. Publication of a newer generation, direct owner writes, rollback of both head and database, and recovery after outer-host loss remain unverified. Management SSH remained connected during the measured boot. [Entry implementation](../../prototypes/g4_cognition/persistent_store.py) · [Trial driver](../../prototypes/g4_cognition/persistent_stage.py)

The initial management login reached Reef and its sudo session did not complete. The replacement authenticated session performed the trial. The first read-only preflight stopped on a missing temporary invitation receiver from an earlier experiment. A second preflight inventoried the two absent temporary receiver files and verified the twelve historical durable files and provider ledger. Neither preflight issued a Habitat opportunity. Both readbacks are retained as `operator/reef-run-1.zip` and `operator/reef-run-2.zip`.

## Evidence and verification

Before installation, Reef passed 84 checks across cognition, guest controls, scheduling and private preferences. The independent verifier matched 9 guest-originated frames to the raw serial capture, reconstructed 16 wire frames, reopened both SQLite branches and checked all 31 live manifest entries. The sealed archive readback covered 53 outer members and 149 members of seven nested ZIPs. [Independent verifier](../../prototypes/g4_cognition/verify_persistent.py)

| Restricted artifact | SHA-256 |
| --- | --- |
| Operator package `g4-persistent-state-evidence.zip`, 328,252 bytes | `addeaf1b0acc1e196f577fb73360b7c4f8bf8f0feaf27e8835cdd90a88759c47` |
| Operator `archive-manifest.json` | `3f9e6c98a4c3b74d2ddb130ea8ad1e05f613865c1013fa6d6a6f0f794c2c9b6b` |
| Frozen terms `operator/accepted-design.txt` | `638148325bae9c288673dead1a87a7aaa4c43618d8f0a5387512c5e1da48e0dd` |
| Frozen source `operator/source-3.zip` | `b537a23f71b67acf06c0a81eb5655f1636c67567bcc51fa35fa5ff5cf74473b8` |
| Reef readback `operator/reef-run-3.zip` | `ccf6b091539a1874e544761817fa77800ff9f7bbb193880a9d40d68cea3419ea` |
| `live/evidence-manifest.json` | `8b727c7a3e65134086f45fa8239968be8f66805107ae55e4f5e6fc50789d2cac` |
| `operator/independent-persistent.json` | `946e40d5f0dd2995b959469c131a7b0ba1045fa529c1528010f1c266452c084b` |
| Enrolled and released database | `45ff35f0fb37af935946c6bb4bdad57f9764210335e5fc883ad62f018e8b75fb` |
| Isolated old database before and after the probes | `78be1c52b79f466d6c7181bc6fdaf57092a2cc8f5f4a0ec113eea14c03096dd2` |
