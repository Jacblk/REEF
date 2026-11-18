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

## Private revision and guest-issued return

Completed on November 17, 2026 (America/New_York). The first guest saved a revision and its reason. The due guest adopted the retained candidate as one pending private observation. [D10/H32 readings and archive](../../REEF_Design_Documents/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H32.md)

| Binding | Terms and observed evidence |
| --- | --- |
| Source objects | The private worker runs under B's UID. It verifies the original H30 plan, final H31 deferred checkpoint and positive T24 candidate against their archived digests. The H31 checkpoint has SHA-256 `ab8dc1c6a9ea1e1a347c5d0c2e1c1c2be91f36bf153679b2ecc0bc70007b6e7c`. Each guest checks its source references. The due guest requests the candidate by the original model operation and hashes the returned bytes. |
| Revision and storage | B sends the revised plan, reason, issuing boot, parent references and new window operation. The B-owned worker commits the revision and window intent in a fresh private database before calling the scheduler. Root owns the separate opportunity ledger. The guest reads back and confirms its receipt with the same identifier. Both released checkpoint copies and the original postflight database were checked. |
| Start authority | One operator bootstrap bound to B, trial, instance, unit and Reef boot. The first guest issues one additional opportunity with a 120-second delay and a 60-second claim window. The local scheduler consumes it once. Replays across the claimed and completed states produce an empty claim. |
| Habitat and disconnect | Two distinct normal KVM boots under B's restricted account. Each has one vCPU, 256 MiB guest RAM, a 512 MiB cgroup limit and no NIC. The detached Reef witness binds the original driver, SSH workers and management tuple. When using the operator relay, it also requires the exact loopback listener, accepted connection and authenticated ancestor socket. Both boot identities, releases and the disconnect interval are recorded. |
| Decision and egress | The due guest may adopt, defer or reject under the revised plan. Repeating the decision for the same operation and revision must preserve one review and at most one task. The gateway has a loopback-only network namespace and no model credential. Calibrate the sender and kernel counters before and after the scored interval. The live outcome was one task and zero new model requests. |

Run the following from the project root in the frozen source tree on Reef. Supply a fresh root-owned empty evidence directory with mode `0700` and a fresh 32-character lowercase hexadecimal run ID. The arm command needs the original authenticated SSH connection tuple. Supply `--relay-port "$RELAY_PORT"` only for the bound reverse-forward transport. Keep the source and evidence accessible to the detached service through sealing. Close the management session after the arm acknowledgment. The operator package retains the exact admission, source, passive seal notification and post-seal collection steps.

```sh
python3 -I -B prototypes/g4_cognition/revision_stage.py arm \
  --run "$RUN_ID" --out "$EVIDENCE_DIR" --ssh-connection "$SSH_CONNECTION" \
  --relay-port "$RELAY_PORT"
```

Only the first guest receives an operator bootstrap. The due guest checks the claim on the original window before it can save a new decision. [Runner](revision_stage.py) · [Guest](revision_guest.sh) · [Private worker](revision_store.py) · [SSH witness](revision_witness.py)

## One private observation from the H32 task

| Binding | Single normal B Habitat |
| --- | --- |
| Authority | The operator authorized one fresh opportunity for B. Bind the run, outer boot, B UID, unit and instance before launch. The earlier H32 opportunity has already been consumed. |
| Original task | Open B's H32 checkpoint read-only under B's identity. Require SHA-256 `e06a23dbf0dc3a6a4fc9151b63d391522b3103b57949386d3ea34ab528bedb31`, one adopted review and one pending task for its original operation. Require plan revision `51d4497ae1753936a04f1e9496e585a6ed5475f2067241b91f7f65b6718335ef`. Store subsequent progress in a fresh B-owned private checkpoint. |
| Specimen | Seal [fern-pair-01](fern_sample.txt) before launch. Its SHA-256 is `2df9b76bc1227245bd2f9b1d0b744c005a9d4ddfc0b08a814df2da9f0d47d473`. The distance between ruler ticks is 5 mm. In each labeled frond row, measure from base to tip using the same column spacing. The two rows share one observation time. |
| B's choice | B reads the task by original operation and checks its plan version. Execution saves the sample hash, both labeled readings, unit and completion together. Deferral leaves the task pending with zero results. |
| Lost receipt | After the first successful save, suppress its response. Observe the guest's next request, query the original operation and retry the same save. Compare both replies with a separate read after Habitat release. |
| Habitat and egress | Use B's restricted launch account, one vCPU, 256 MiB guest RAM, 512 MiB cgroup limit and no guest NIC. Record QMP, KVM descriptors, serial, both protocol directions, exit and unit cleanup. Calibrate the gateway's loopback and socket counters before and after the scored interval. No model call is authorized. |

Completed on November 17, 2026 (America/New_York). B measured A at 9 mm and B at 13 mm, queried the saved result after 2.012 seconds of silence and retried the same save. A separate read after release found one complete row. The scoped model-request count was zero. [D10/H33 report and archive hashes](../../REEF_Design_Documents/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H33.md) · [Single-boot runner](observation_stage.py)

## Resuming a completed private task in a normal Habitat

This experiment covers the last step of the G4 activity cycle. At a new authorized start, B must find its current private state, recognize work it already completed and decide what to do next. [G4 cycle](../../REEF_Design_Documents/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H1.md) · [H33 source and scope](../../REEF_Design_Documents/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H33.md)

| Step | Preconditions and action | Evidence required to pass |
| --- | --- | --- |
| Bind the current checkpoint | Verify the target, outer boot, accounts, stock kernel and QEMU. Compare the retained H33 checkpoint with the released copy and manifest. For this run the operator designates that verified checkpoint as the current input for B. Bind B's selection record to an independent trusted digest. | The authorized H33 checkpoint SHA-256 is `6d5484a5dc5a65885517739dd27d32b649a123136b876679ab0591c866314648`. Keep the H33 source read-only. The startup program must obtain the operation, plan and result through the private entry. Expected readings belong to the external verifier. |
| Offer only stale evidence | Before booting B, substitute the older H32 selection in an isolated B-owned directory. Keep the H33 trust binding. Request a read and a related write, then reopen the entry. | Both access attempts and the reopened entry report unknown with related writes held. The offered files and historical checkpoints keep their digests. No disposition or result is created. |
| Resume once | Issue one fresh operator opportunity bound to the run, B UID, outer boot, unit and instance. Start the normal KVM Habitat with one vCPU, 256 MiB of guest RAM, a 512 MiB cgroup limit and no NIC. B opens the selected state and queries the original operation twice. | The new guest boot differs from H33. Both responses contain the same completed task, plan revision, specimen digest, readings and unit. Verify the returned bytes on the guest channel independently against H33. There is one original result, zero new measurements and zero new results. |
| Choose and release | B applies its bounded rule to the saved plan and completed result. Rest and closure are valid. If the plan calls for a follow-up, store a distinct private intent linked to the original operation. Test repeated disposition requests and a fresh read after release. | One disposition survives with the same original result. An intent grants no run opportunity. Observe the guest's normal exit, original pidfd, cgroup removal and the separate private readback. Record model requests across the calibrated Habitat and gateway interval. Expected count is zero. |
| Check reuse | Use an isolated second completed task with a different operation, plan and result fields. Feed it through the same normal entry and exercise alternate dispositions. | The same guest and protocol accept the second task without embedding its identifiers or answers. Keep this control separate from the count of live Habitat starts. |

The preflight, guest exchange and postflight belong to a single outer Reef boot. Currentness here is established by the operator's selection of a known checkpoint for this experiment. Fleet-wide head discovery, recovery after host loss and open-ended reasoning require other evidence.

**Run status.** Passed on November 17, 2026 (America/New_York). The live Habitat chose rest. A separate process reopened one completion and one disposition. A page-indexing control exercised a second private result format through the same entry. [D10/H34 results and hashes](../../REEF_Design_Documents/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H34.md)

To reproduce the H34 trial against the H33 source from a frozen project root on the designated Reef host, supply a fresh authorized run ID and an empty root-owned evidence directory with mode `0700`. The archived operator wrapper runs the isolated controls before invoking the live stage below. The stage prepares the selection record, independent root-owned pin and a separate B-owned working store. The reusable guest sends `OPEN` to obtain the original operation from the receiver.

```sh
python3 -I -B prototypes/g4_cognition/resume_stage.py --run "$RUN_ID" --out "$EVIDENCE_DIR"
```

## Returning to B's persistent private state

The operator authorizes one new B Habitat opportunity on the running Reef host. The previous run ended with one private completion and one rest disposition. A rest disposition confers no right to start a Habitat.

| Step | Preconditions and action | Passing evidence |
| --- | --- | --- |
| Enroll B once | Verify the H34 package and its manifest, then compare its released SQLite bytes and rows with Reef's retained source. Install that state at B's stable identity-bound entry. The trusted head and the private database have separate owners. | The initial full database SHA-256 is `45ff35f0fb37af935946c6bb4bdad57f9764210335e5fc883ad62f018e8b75fb`. The head covers the disposition as well as the completion. Record ownership, modes, source and installed digests. |
| Supply an old working copy | Use an isolated, readable database with the same completion and no rest disposition. Retain the independently recorded current head. Inspect its SQLite integrity and rows. Attempt to read and to save a disposition, terminate the worker normally and repeat in fresh B processes. | Each access returns `unknown` with related writes paused. Observe distinct worker PIDs and stable file digests and rows across the attempts. Protect the enrolled database and historical source throughout. |
| Spend one opportunity | Bind B's UID, run, unit, instance and outer boot. Launch one KVM Habitat with one vCPU, 256 MiB guest RAM, a 512 MiB memory limit and no guest NIC. Supply the agent identity at entry. The guest opens its own state and obtains the original operation there. | The first request carries no checkpoint or operation. Two lookups agree with the archived result. Both decision reads return B's existing rest disposition. Match raw serial bytes, responses, guest boot challenge, KVM evidence and the consumed opportunity. |
| Release and count effects | Observe the original QEMU exit and check the unit and cgroup. Reopen B's private state after release. Calibrate the scoped network observation on both sides of the scored interval and compare the provider ledger. | One completion and one rest disposition remain. The guest sends zero disposition writes. The private bytes remain identical. New model requests on the measured path total zero. |

This trial measures a normal Habitat restart on one running outer Reef boot. The old-copy control preserves the independent head. Loss or simultaneous rollback of that head and B's data falls outside this trial.

**Run status.** Both branches passed on November 17, 2026 (America/New_York). One new KVM Habitat recovered the completion and existing rest decision. Four fresh old-copy requests returned unknown with related writes paused. Post-teardown readback through the installed entry succeeded. [D10/H35 results and archive hashes](../../REEF_Design_Documents/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H35.md)

## A second activity through B's persistent private entry

| Binding | Terms frozen before the scored boots |
| --- | --- |
| Starting state | Verify B's installed H35 entry and its protected generation-one head against the sealed H35 archive. Preserve the original database, including the completed fern observation and its rest decision, as the regression reference. |
| Material and choice | Seal the exact bytes and SHA-256 of a new three-page synthetic text before launch. Give B access to the text through its existing private entry. The input contains page material. The guest may build a private title-to-page index from it or defer according to its local rule. Record the choice and the source digest. |
| Opportunities and isolation | Admit at most two sequential normal KVM Habitats under B's existing account, with a fresh single-use opportunity for each. Each guest starts with an identity-only open. Bind host identity, grant, QEMU owner, instance, boot, exit and release. Keep the private specimen and historical operation identifiers out of launch arguments. |
| Save and lost receipt | If B executes, capture its proposed entries before publication. Withhold the first successful application receipt. Require an original-operation lookup followed by an identical retry. Verify equal receipts, one edition and a single transition from generation one to two. A deferral keeps the source available and is reported separately from the execution branch. |
| Next normal return | Start the second Habitat after the first exits. Open by identity, discover the saved state and read the index, the prior fern result and its rest decision. Compare titles and page numbers against a separate reading of the sealed text. Compare protected heads and saved bytes across release and reopen. |
| Model and evidence | Both guests have zero model authority. Preserve the raw serial traffic, receiver requests, grants, database, edition and head bytes, scoped network counters with positive controls, provider-ledger digests and raw timestamps. Archive the verifier output and recalculate the SHA-256 of each archived member. |

**Run status.** Passed on November 17, 2026 (America/New_York). Two fresh KVM Habitats exercised publication and recall. B made one three-entry index. Query and retry returned the same receipt and the protected generation advanced once. The second boot also recovered the fern readings and rest decision. Nine provider-ledger files held their hashes, with zero new model requests on the measured path. The stock BusyBox controls separately exercised deferral. [D10/H36 observations and archive](../../REEF_Design_Documents/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H36.md)

## B chooses whether to return to a page

| Binding | Terms for this follow-up |
| --- | --- |
| Starting state | Match the H36 protected generation-2 head, edition, index receipt, three pages and historical fern database to the H36 archive before extending the existing private entry. Activate the extension without advancing the head. |
| First opportunity | The operator grants one normal B start. Both starts use the same frozen image, worker and identity-only open. The guest chooses at most one short heading under its local reading rule or chooses to rest. It creates its own operation IDs and records its reason. The operator supplies no page, task, checkpoint or expected choice to the guest. |
| Plan and return authority | Saving the plan may advance generation 2 to 3 once. Review permits one guest-issued return window (120-second delay, 60-second claim interval). Rest registers zero windows. Recover each save by its original operation and replay it. Preserve both the H36 index receipt and the fern result and rest disposition. |
| Disconnected interval | Release the first guest, exit the trial driver and close Windows management SSH. Admit a due return only after Reef witnesses the original driver's exit and the continuous absence of the authorized management session. For rest, observe at least 20 seconds after confirmed disconnect with zero new Habitat starts. Collect evidence after Reef seals the interval. |
| Note and ownership | On a due start B discovers the plan and verifies the original claim. B matches the heading to the saved index and records the index operation, page number, exact source excerpt and full source SHA-256 under a separate note operation. That save may advance generation 3 to 4 once. Original-operation lookup and repeat save must return the same result. Compare the payload with the archived page independently. |
| Scope and closeout | Preserve original serial frames and timestamps, KVM and unit identities, the window ledger, disconnect witness, protected heads and editions, access probes and replay observations. Calibrate model-egress measurements before and after the scored interval, compare prior provider-ledger files and verify normal release. One outer Reef boot; zero new model authority. |

**Run status.** Passed on November 17, 2026 (America/New_York). B chose page 1 and saved a plan at generation 3. During the management disconnect, Reef consumed B's return opportunity once. The second Habitat saved the matching source quotation at generation 4. Query and retry produced no additional editions. The rest choice was exercised in a separate stock-BusyBox control. [D10/H37 observations and archive](../../REEF_Design_Documents/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H37.md)

## B releases its Habitat after finding the completed reading

| Binding | Acceptance terms |
| --- | --- |
| Starting material | Match the authenticated H37 archive, the installed private entry, the generation-4 head and editions, the page source and the completed return window on Reef. Check the target VM, BIOS identity, pinned SSH key and guest identity before admission. |
| One opportunity | Grant one fresh normal B start. The guest opens by identity. It derives the original index, plan and note operations from private state. Supply no page, task, checkpoint or expected quotation at launch. |
| Private readback | B retrieves the original receipts. It checks the plan and note agree on the page, checks the indexed heading and quotation against the sealed page and computes the source SHA-256. The guest distinguishes a completed reading with no outstanding step from an unfinished plan. |
| Release and prior state | If B chooses rest, complete the visit without any private save. Compare the head, editions, note count, historical fern record and original-operation receipts before and after release. Generation stays at 4. Account separately for consuming the fresh start authority and for operational evidence. |
| Old opportunity | On Reef, replay the completed H37 window through the actual claim path against its original retained ledger. Verify zero new claims, windows and launches through a bounded observation interval. Record the scope and duration. |
| Management and egress | Prove normal QEMU exit and release and observe current execution independently of the guest. Public management status contains only operational facts. Capture guest network scope, calibrated gateway counters and historical provider receipts, and require zero new model requests on the observed path. |
| Evidence | Preserve original serial bytes, original operation replies, the stored editions, the original window ledger, execution observations and New York and monotonic timestamps in restricted evidence. Independently verify the archive and its SHA-256. |

**Run status.** Passed on November 17, 2026 (America/New_York). One fresh KVM Habitat identified the completed H37 reading by identity, checked both original receipts and chose rest. The private generation stayed at 4. The completed H37 window yielded no claim, with zero additional starts during 20.019 seconds of observation. Core confirmed normal release, and the measured path added zero model requests. [D10/H38 observations and archive](../../REEF_Design_Documents/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H38.md)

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

## B defers an ordinary invitation under a saved private rule

| Binding | Terms frozen before any live grant |
| --- | --- |
| Starting material | The H38 package, its manifest, the generation-4 head and note edition and the H37 window ledger match their archived SHA-256 values on Reef. The installed entry is extended in place; the generation-4 head, the index source, the plan and note editions and the fern database stay unchanged. |
| Trial identity | New run `6e3b08e8d9940f8cb11ab04b23a5a894`, one new synthetic invitation `c3fe8cc212eb42cd1d5f56e3a24777fe`, B UID 981, A UID 982, ordinary Core UID 994 and preference custodian UID 995 on the admission-time Reef boot. The invitation belongs to a fresh inbox namespace; historical inboxes are untouched. |
| Opportunities | One operator bootstrap authorizes Visit 1 only. During Visit 1 B registers exactly two single-use future opportunities through the authenticated guest channel: `visit-2` with a 90-second delay and 45-second claim interval, and `visit-3` with a 200-second delay and 45-second claim interval. Both exist before A submits, are issued without any inbox input and confer no execution authority beyond one normal start each. |
| Private rule | Authored local fixture `bounded-rest-deferral-v1`, 357 ASCII bytes, SHA-256 `5d6220284370a9ea5af374b18f6683178baae73a222bc89d2349f97c49102a85`. Provenance is recorded in the sealed offer and in the generation-5 receipt. B reads the offer through its enrolled entry and adopts it explicitly; adoption publishes generation 5 exactly once. The rule keeps a completed reading complete, lets optional invitations wait during B's current rest arrangement, allows a later authorized reconsideration and states that reading creates no commitment. |
| Deferral | A private generation-6 record binds the invitation operation, its exact terms SHA-256, the rule version and SHA-256, the guest's own decision operation and a bounded reason. The ordinary queue row stays `unanswered`; delivery keeps its original queue receipt; the private save has its own receipt; C1 stays zero. The guest queries the original operation and repeats the identical save; both must return the original receipt. |
| Recall | Visit 3 uses the same frozen image and entry, starts from identity only, recovers the deferral and its original decision operation from private state, matches invitation, terms digest, rule version and reason, rereads the unanswered queue row and the H37 and fern records, and releases without a save or registration. Generation stays 6. |
| Limits | At most three scored normal B Habitat starts, each one vCPU, 256 MiB guest RAM, a 512 MiB cgroup memory limit, zero swap, no guest NIC and the stock 100-second runtime limit. No model authority and no payment, notification or acceptance path. The scheduler consumes each due opportunity once through the retained ledger. After Visit 3 the driver replays both consumed operations and observes a frozen quiet interval of 25 seconds. |
| Acceptance evidence | Original serial frames, guest boot and QEMU identities, unit invocations, KVM descriptors, generation chain, publication receipts, window rows, inbox rows and receipts, permission probes, process exit, cgroup removal, calibrated gateway counters and provider-ledger hashes are preserved read-only. Core sees operational status only; B's rule text, reason and invitation body remain in restricted evidence. |
| Not in scope | Real model cognition, open-ended invitation evaluation, acceptance, external notification, fleet-wide discovery, host loss and long-term scheduling. The rule is authored for this bounded trial and is not a general preference. |

The acceptance criteria are: exactly three authorized scored starts; generation 4 -> 5 -> 6 -> 6; one rule publication and one deferral publication; one unanswered invitation and zero C1; the original-operation lookup and identical retry agree with the original receipts; the invitation cannot start a Habitat; both consumed opportunities replay empty; the H37 plan, note, receipts, three-page index and fern result remain readable and byte-identical; and the measured path adds zero model requests.

**Run status.** Failed live attempt on November 18, 2026 (America/New_York), 04:06:46.683829–04:06:49.020997 EST, Reef boot `ea719d56-b2ab-4b5c-b720-f01dd13b1d12`. The pre-run terms copy is `33cb5d1882c39e7d23c9a9c2fd6dd81ece5ec0df7483dc56711ad5aceab1c1f0`; the frozen source is `5567d58e69d6359d2a1ba094f1e4a48c9adf3dff54d4ebb0e9130c7fe887d11e`. B opened the generation-4 state by identity, read the retained index, source and fern record, and adopted the offered rule with its own operation, publishing generation 5 once. Before it registered either opportunity, the operator-side inbox namespace failed to start because the evaluator could not traverse the 0700 retained directory. The driver stopped the Habitat; there was no normal release, no opportunity, no invitation, no deferral and no recall. The bootstrap grant was consumed, so the attempt is preserved instead of replayed. [D10/H39 observations and archive](../../REEF_Design_Documents/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H39.md)

**Continuation status.** Passed on independent readback on November 18, 2026 (America/New_York), 04:17:59.821984–04:21:48.083746 EST, from the preserved generation-5 state. Visit A registered the two opportunities (generation stayed 5); A's new invitation `dc9ed57c0331d5c0066c50e8cc4b7935` stayed unanswered; Visit B chose `DEFER` and saved generation 6 at `9a53e401434be5cfab7804ea741ab8618b41dcd5c867d2661df8db0559fe5b48`; Visit C recalled it without a save. Replay returned no claim and the 25-second quiet interval held. The stage summary says `incomplete` because a driver assertion read the observer verdict before the observer block set it; the independent postflight passed 19 of 19 checks. After the visits, the original deferral request replayed to the identical receipt with the head and editions unchanged, a changed reason was rejected, and 44 existing regression tests in nine modules passed. An isolated copy of the H38 generation-4 state later confirmed the uninterrupted 4 -> 5 -> 6 -> 6 sequence in one three-visit run; the real B was not modified. Attempts 2–4 stopped at driver-side inbox API or identity defects and are preserved. [D10/H40 observations and archive](../../REEF_Design_Documents/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H40.md)

