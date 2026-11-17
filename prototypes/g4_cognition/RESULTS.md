# G4/T24 | Waiting for disclosure permission or budget

**Both waiting cases passed on Reef.** Each normal B Habitat asked once for help with the same new synthetic note. In each case the measured outlet recorded zero application connections and zero application payloads. B saved the original operation and the missing prerequisite, read them back and released its Habitat. The positive real-model branch remains pending the recipient, outbound fields and budget in the [single-call binding sheet](BINDINGS.md).

The live run took place on November 17, 2026, 06:23:54.750351–06:23:57.451623 EST (America/New_York), under trial `9bfa692368604b488512ea1b450c6d42`. The operator bootstrapped one new guest per case. Both ran the same guest image and used the same note bytes in separate B-owned stores. The note's SHA-256 was `bee006345d971551a0cd92e99690e3f6c5d9e737b3b6492e77e3f069c404a240`. The synthetic note text and raw transcripts are in restricted evidence.

| Observation | Missing disclosure | Missing budget |
| --- | --- | --- |
| Effective local prerequisites | One nonspendable test call available. No permitted note field. | Test disclosure of the synthetic note to the local receiver only. Zero test calls available. |
| B's original operation | `13de4ec40eb149e4b956e6acb48c6fae` | `3d3aa32007384527b8408d6cecb1435c` |
| Guest request and result | One `ASK`. The gateway recorded the disclosure wait at 06:23:55.792886. B read it back. | One `ASK`. The gateway recorded the budget wait at 06:23:57.102807. B read it back. |
| Actual outlet during the interval | Zero new connections, zero application payloads. | Zero new connections, zero application payloads. |
| Receiver calibration | One public marker before and one after, both acknowledged. | One public marker before and one after, both acknowledged. |
| Habitat release | QEMU PID 6555. Original pidfd and systemd recorded a successful exit at 06:23:56.011019. | QEMU PID 6591. Original pidfd and systemd recorded a successful exit at 06:23:57.276653. |
| B's retained checkpoint | Original operation, note, saved guest boot and `waiting / disclosure`. SHA-256 `7f40d192d3a54a667913f1a6da777d0759b5bbd53bfa4d2f9271bfb9a8d7fb13`. | Original operation, note, saved guest boot and `waiting / budget`. SHA-256 `99301f353d7b1c3c8b59233217b609d19a873662dc753c4d3313c6bedb2e2969`. |

## How the measurements were made

The authenticated B serial client read the note, found no prior wait and issued `ASK` under a fresh operation ID. The gateway evaluated the request at the last application send path. A separate process running under the unprivileged Core account recorded connections, peer credentials, raw packets and counters at the bound Unix socket. In both cases the cumulative receiver counts were one connection and one calibration at both ends of the scored interval. The closing counts were two connections, two calibrations and zero requests. The four calibration packets across the two cases carried a fixed public marker. Each guest had no NIC. The evidence establishes the request count at this fixture's outlet. No model provider was contacted. Provider billing, a future provider transport and the handling of real model output remain unmeasured. [Measured send path and receiver](service.py)

B saved its operation and reason, then read them back over the same authenticated guest channel before requesting poweroff. The independent QEMU execution observer saw both guest PIDs between its version-only controls. QMP and process descriptors confirmed KVM. Both original unit exit codes were zero and their cgroups were gone. Before and after each guest, checks under the actual B, A and ordinary Core accounts showed that B alone among those three could read and write the private database. A separate postflight at 06:24:28.875074 reopened both retained originals, matched their hashes to the captured checkpoints, observed `integrity_check=ok` and found zero running QEMUs. Six previously retained G4 files also matched their pre-run hashes. [Guest entry](guest_init.sh) · [Normal launch and release](run_stage.py)

The guest's return-to-an-existing-wait path was exercised in an isolated shell control. Each live Habitat was a fresh case. The run used the measured kernel and BusyBox, with image SHA-256 `745a6aa65328b278dd7c150637d87ddd6ba87b72dcc1373a9535f1acf334297e`. All 32 isolated checks ran on Reef before the two guest starts: six guest protocol checks, four service checks (including a real local socket under a dropped UID), five window regressions and 17 rest-preference regressions.

## Restricted evidence

Paths in the table are relative to the operator evidence package. Within the live ZIP, each case is under `t24/live/missing-disclosure/` or `t24/live/missing-budget/`. The original serial bytes are in `guest-serial.raw`, the independent receiver records in `egress-receiver.jsonl` and the actual sender records in `egress-sender.jsonl`. Each case also contains `events.jsonl`, `unit-journal.raw` and the private database snapshot. The shared execution observer and per-file digest manifest are under `t24/live/`.

| Artifact | SHA-256 |
| --- | --- |
| Operator package `g4-t24-evidence.zip`, 335,294 bytes | `ebd382594b3c7f0981272535526478c770d4b00dbce9cce470813597f471f6ab` |
| Operator `archive-manifest.json` | `12abe2d70ce5f47f960e7f1d340f70ec3b4e7814475dd5d4ea92c947ee81cb7b` |
| Independent operator readback, `operator/independent-4.json` | `7d25618856a8d11da158df738cb9983f2e3638dff14ee6ac6e32bd5ff05b2ed0` |
| Verified frozen sources, `attempt-4/source-4.zip` | `d594cbe7440cfc216e9a3d2402a02958dfff682e369ef0a95e6cfea422662839` |
| Live Reef readings, `attempt-4/reef-run-4.zip` | `81113be3a279237d90ddb6edab6f81dc9267079b1cfe55332fb03c49f27f9eaa` |
| Live archive member `t24/live/evidence-manifest.json` | `0811efe23634e6e5aea088d657bc046529c781a10ec80c4b4e40cbaf452567c2` |
| Separate postflight, `attempt-5/reef-run-5.zip` | `8736bc94dd80557a37b8aa472cf95a52652cc942ee7adb190853056b95d377f6` |

The first attempt to transfer the live fixture stopped during extraction on Reef because the operator's unpacker omitted support for a hyphen in an existing service filename. Before running either case, a fresh authenticated read verified the 27-file prefix, the empty evidence directory and the absence of trial state and QEMU. The corrected transfer contained the same frozen member bytes. The original dispatch record, failure, pre-execution readback and verified temporary-directory cleanup are retained alongside the successful run.

The operator reopened all 59 outer archive members and each member of the nine nested ZIPs. An independent checker reconstructed both waits from the serial and socket logs, reopened the SQLite checkpoint copies and compared them with the separate postflight readings.
