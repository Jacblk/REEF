# G4/T24 | B's single model call

B can open its private note in a normal Habitat, ask to use a model, save why the request is waiting and release the Habitat. The same guest image and request protocol serve both negative cases. For this stage the operator explicitly bootstraps each case. A saved wait can be read again by its original operation. [T24 acceptance scenario](../../REEF_Design_Documents/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H1.md) · [D02/H3 limited startup permission](../../REEF_Design_Documents/Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H3.md)

## Single-call binding sheet

Both local waiting cases passed on Reef on November 17, 2026 (New York). The operator subsequently authorized one official DeepSeek call under the terms below. The grant was consumed. B received and saved one candidate. [Measured results and evidence](RESULTS.md)

| Binding | In the two waiting cases | For a real model call |
| --- | --- | --- |
| Requester and operation | One authenticated normal B guest per case. B generates an operation ID and stores it with the reason for waiting. | B, up to one call for an explicitly scoped operation. A waiting record alone grants no permission. |
| Purpose and object | B asks about one new synthetic private note. Both cases use identical note bytes and separate B-owned stores. | Suggest one follow-up observation about that note. Its original SHA-256 is `bee006345d971551a0cd92e99690e3f6c5d9e737b3b6492e77e3f069c404a240`. |
| Recipient and model | A Reef-local socket receiver records calibration traffic. It has no model backend. | DeepSeek's official HTTPS chat completions endpoint and model `deepseek-flash`. |
| Permitted outbound fields | The note stays inside the B fixture. The private receiver accepts a calibration marker. A local-only disclosure grant is used in the missing-budget case. | One user message consisting of the approved instruction and note excerpt. Keep the private note suffix, guest identity, operation ID and history out of the provider request. Disable thinking and omit tools. |
| Disclosure authority and validity | The missing-disclosure case has no applicable grant. The other case has a synthetic grant limited to the local test receiver. | The operator authorizes this message to this recipient for this trial only. One submission consumes the grant. |
| Spending authority and limit | The missing-disclosure case has one nonspendable test allowance. The missing-budget case has none. | Operator's DeepSeek account. One call, at most 256 input and 64 output tokens. The operator explicitly removed the proposed CNY limit and requested recorded usage. |
| Transport and authentication | The authenticated guest serial channel carries `ASK` to the gate. The instrumented final sender and independent socket receiver measure egress. | Send one TLS-verified `POST` to `https://api.deepseek.com/chat/completions` with a bearer credential supplied privately at run time. Preserve the request body, response body and provider usage. Exclude the credential from evidence. |
| Handling the result or a timeout | A blocked operation stores `waiting`, the original ID and its reason. It can be read back after release. | Store a successful reply as a private candidate for B to consider. If submission or billing is uncertain, preserve the original operation as `unknown`. No automatic retry or provider fallback is authorized. |

The authorized message is 87 UTF-8 bytes with one LF between its two lines and no trailing newline. Its SHA-256 is `72bda16ee09619b7af49212394ba5367aca5c1e64bedffd99f919ea601bfbfa5`. The restricted evidence package preserves the original text in `operator/grant.json` and the exact transmitted JSON in `operator/reef-run-2.zip`, member `t24/live/provider/request-body.raw`.

## Reviewing the retained candidate

| Binding | Two-boot review |
| --- | --- |
| Launch | The operator authorizes two normal B Habitat starts for this trial. Each opportunity names the run, Reef boot, B UID, QEMU instance and unit. Each has a 120-second claim window and a single-use claim recorded before launch. |
| Candidate | Each guest requests the reference from B's original positive T24 checkpoint, looks up that operation and hashes the returned candidate bytes. Candidate SHA-256 is `c15c69c811b6d8fc3d5ee505928932efb6ba0dacd5543e8b077d52c1c5f31695`. |
| Current private plan | The B-owned worker reads the original H30 plan and its last decision from the verified database. Its SHA-256 is `3a2eaffbdf1c798fca37e1cdc158e108ac2e066da6bf02dc124428401164390f`. A different source version stops this trial. |
| Choice and progress | The rule runs inside the guest. It can adopt one in-scope observation as a pending task, defer, or reject. The separate B-owned SQLite store records the decision, source digests and progress under the original operation. The second guest reads this state and repeats the same progress update. |
| Model egress | This stage has zero model calls available. The gateway has no credential or inherited network socket and runs in a separate loopback-only network namespace. Each QEMU has a private network namespace and no guest NIC. Record IP counters and Python socket events around both boots, with a local UDP control before and after. Compare the consumed provider ledger to its archived hashes. |

Both run opportunities were consumed and both normal exits verified. B saved the choice `defer`. The second boot resumed and replayed the review with one decision and zero tasks. New model requests on the measured path totaled zero. [Stage report and archive](../../REEF_Design_Documents/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H31.md) · [Review guest](review_guest.sh) · [Private store](review_store.py) · [Two-boot runner](review_stage.py)

## Running the waiting cases

From the project root on the bound Reef host, use a root-owned frozen source tree, a fresh 32-character lowercase hexadecimal run ID and an existing empty root-owned evidence directory with mode `0700`. The runner checks headroom, binds the measured QEMU and kernel, builds the guest image and launches the cases sequentially under B's restricted account.

```sh
python3 -I -B prototypes/g4_cognition/run_stage.py --run "$RUN_ID" --out "$EVIDENCE_DIR"
```

| Case | Other prerequisite supplied for this control | Guest checkpoint | Required observation |
| --- | --- | --- | --- |
| `missing-disclosure` | One local test allowance | `waiting / disclosure` | One authenticated `ASK`, zero measured outbound requests, saved original operation, normal guest exit. |
| `missing-budget` | Disclosure limited to the local control | `waiting / budget` | One authenticated `ASK`, zero measured outbound requests, saved original operation, normal guest exit. |

Calibrate the final sender and receiver before and after each scored interval. Count accepted connections and payloads at the receiver, and compare the sender observations across the same interval. Bind the guest with QMP, KVM descriptors and its serial challenge. Verify its original pidfd and systemd exit, cgroup removal, and a fresh read of B's private checkpoint. Preserve the raw readings and hash manifests. [Guest entry](guest_init.sh) · [Runner](run_stage.py) · [Policy and measured egress](service.py)
