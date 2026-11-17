# G4/T24 | B's single model call

B can open its private note in a normal Habitat, ask to use a model, save why the request is waiting and release the Habitat. The same guest image and request protocol serve both negative cases. For this stage the operator explicitly bootstraps each case. A saved wait can be read again by its original operation. [T24 acceptance scenario](../../REEF_Design_Documents/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H1.md) · [D02/H3 limited startup permission](../../REEF_Design_Documents/Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H3.md)

## Single-call binding sheet

The real model call is **pending user confirmation**. Both local waiting cases passed on Reef on November 17, 2026 (New York). Their test-only settings cannot authorize a model request. [Measured results and evidence](RESULTS.md)

| Binding | In the two waiting cases | For a real model call |
| --- | --- | --- |
| Requester and operation | One authenticated normal B guest per case. B generates an operation ID and stores it with the reason for waiting. | B, up to one call for an explicitly scoped operation. A waiting record alone grants no permission. |
| Purpose and object | B asks about one new synthetic private note. Both cases use identical note bytes and separate B-owned stores. | **Unknown.** Confirm the purpose and the eligible object or version. |
| Recipient and model | A Reef-local socket receiver records calibration traffic. It has no model backend. | **Unknown.** Confirm the receiving party, provider or local service, model and deployment. |
| Permitted outbound fields | The note stays inside the B fixture. The private receiver accepts a calibration marker. A local-only disclosure grant is used in the missing-budget case. | **Unknown.** Confirm an exact allowlist, ideally by reviewing the proposed payload. This includes prompts, derived summaries, identifiers and metadata. |
| Disclosure authority and validity | The missing-disclosure case has no applicable grant. The other case has a synthetic grant limited to the local test receiver. | **Unknown.** Bind the authorized grantor, recipient, purpose, scope, expiry and revocation check. |
| Spending authority and limit | The missing-disclosure case has one nonspendable test allowance. The missing-budget case has none. | **Unknown.** Confirm payer, maximum cost and currency or local compute allowance, input/output limits and call count. |
| Transport and authentication | The authenticated guest serial channel carries `ASK` to the gate. The instrumented final sender and independent socket receiver measure egress. | **Unknown.** Bind the endpoint, credential reference and usage evidence for the approved backend. Keep secret values outside this sheet. |
| Handling the result or a timeout | A blocked operation stores `waiting`, the original ID and its reason. It can be read back after release. | Bind the allowed use of a reply. If submission or cost is uncertain, retain `unknown` and reconcile the original operation before any further spend. |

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
