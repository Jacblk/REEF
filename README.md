# REEF

REEF is a concept, architecture and experimental-validation project exploring autonomous Agents, a management Core, execution Habitats, permissions, resource limits and controlled recovery.

The repository contains design decisions, proposals, experimental fixtures and retained evidence. A design proposal or historical experiment does not establish a production capability. Consult each document's confirmation status and measured scope.

## Reading order

Items 36–42 add B136–B142. Read the decisions on
[independent service supervision](REEF_Design_Documents/Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H25.md),
[ordinary wake opportunities](REEF_Design_Documents/Topic_Conclusions/D03_Autonomy_Interests_and_Activity_Rhythms_H2.md),
[fair allocation and status access](REEF_Design_Documents/Topic_Conclusions/D09_Core_Local_Decision_Model_Resource_Allocation_H10.md),
[chat participation and long messages](REEF_Design_Documents/Topic_Conclusions/D07_Communication_and_Collaboration_H6.md),
[model access and account recovery](REEF_Design_Documents/Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H12.md). D04/H25 also records the allocator in merged [PR #88](https://github.com/Jacblk/REEF/pull/88).

[Recovery history and prospective rotation](REEF_Design_Documents/Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H17.md)
covers items 31–35. B131–B135 preserve complete recovery evidence and
permit automatic rotation only for redundant copies under advance terms.

[Member tool calls](REEF_Design_Documents/Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H9.md),
[commands inside QEMU](REEF_Design_Documents/Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H24.md)
and [decision service availability](REEF_Design_Documents/Topic_Conclusions/D09_Core_Local_Decision_Model_Resource_Allocation_H9.md)
cover items 27, 29 and 30. B128–B130 keep work planning and guest logs
with members and distinguish a busy refusal from an effective judgment.

[Snapshot replacement](REEF_Design_Documents/Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H23.md),
[connection storage](REEF_Design_Documents/Topic_Conclusions/D09_Core_Control_Storage_H8.md)
and [per-connection inference](REEF_Design_Documents/Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H8.md)
cover items 23–26. B124–B127 define when a guest can remain running,
how Core preserves the chosen model and when a live inference may retry
despite possible duplicate charges.

[Enrollment](REEF_Design_Documents/Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H11.md),
[host port capacity and deployment changes](REEF_Design_Documents/Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H22.md)
and [interrupted allocation](REEF_Design_Documents/Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H16.md)
explain why registration can proceed after the last whole port block has
been assigned, which installations Core may finish and how a member keeps
its disks during a host upgrade. B120–B123 cover items 19–22.

[Chat storage and recovery](REEF_Design_Documents/Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H15.md)
covers history limits, room for exit and revocation, and consistent recovery
across multiple files. [Chat from registration](REEF_Design_Documents/Topic_Conclusions/D07_Communication_and_Collaboration_H5.md)
explains how one member can start a conversation while another has
unresolved work.

[Control storage](REEF_Design_Documents/Topic_Conclusions/D09_Core_Control_Storage_H7.md) covers emergency controls,
settlement and original requests under disk pressure.
[Communication](REEF_Design_Documents/Topic_Conclusions/D07_Communication_and_Collaboration_H4.md) distinguishes waking a member,
reading a conversation and accepting a collaboration.

[Birth priority and retained storage](REEF_Design_Documents/Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H10.md)
explains when routine work gives way to an approved birth, which requests
a storage shortage affects and when Core must protect the host.

[Member planning and Brain journal storage](REEF_Design_Documents/Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H7.md)
covers how members size their own work and how Core protects unfinished
operations under storage pressure. D02/H7 records B108 and B109.

[Brain operation history and recovery](REEF_Design_Documents/Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H6.md)
explains why a member can continue past 1,024 operations, how to recognize
a retry after compaction and when to pause new work. D02/H6 records B106
and B107.

[Member output events and recovery](REEF_Design_Documents/Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H5.md)
explains which output belongs in a member's QEMU and when Core may reclaim
independent output. D02/H5 records B104 and B105 and the evidence for [PR #68](https://github.com/Jacblk/REEF/pull/68).

[Resource ledger capacity and settled history](REEF_Design_Documents/Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H14.md)
explains when Core can accept new work, what routine cleanup keeps and
when a human can authorize full deletion. D06/H14 records B101–B103 and
the offline evidence for [PR #66](https://github.com/Jacblk/REEF/pull/66).

[Member continuity when model access lapses](REEF_Design_Documents/Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H9.md)
records the removal of the 31-day cutoff and how to handle a lost credential,
an expired subscription or an exhausted allowance. D01/H9 separates the four
confirmed decisions from the implementation proposed in [PR #64](https://github.com/Jacblk/REEF/pull/64).

For the first experiment, read [the member QEMU design](REEF_Design_Documents/Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H20.md).
It describes the Debian guest, member root access, network and snapshot rules,
then compares them with the implementation on `main` after PR #56.
[The implementation and offline checks](REEF_Design_Documents/Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H21.md)
cover [PR #58](https://github.com/Jacblk/REEF/pull/58), including the member's recovery tools and the native checks still needed.
[D10/H41](REEF_Design_Documents/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H41.md)
records the separate lifecycle checks and the outstanding reminder timing issue.

Start with the [current evidence and remaining scope](REEF_Design_Documents/02_Decision_Register.md#current-evidence-and-remaining-scope) for the latest recorded validation status, then use the design documents below for principles and historical context.

1. [Design guide](REEF_Design_Documents/00_Design_Guide.md)
2. [Shared baseline](REEF_Design_Documents/01_Shared_Baseline.md)
3. [Decision register](REEF_Design_Documents/02_Decision_Register.md)
4. [Integrated design](REEF_Design_Documents/03_Integrated_Design.md)

[Publication corrections and preservation](PUBLICATION_NOTES.md) describe the wording corrections, repaired navigation and original-source archive. [External evidence availability](REEF_Design_Documents/Evidence_Access.md) identifies referenced artifacts that are outside this repository snapshot.

The [private-rule revision results](prototypes/g4_cognition/REVISION_RESULTS.md) record the enrolled generation-6-to-7 revision, separately from H40's isolated-copy repair.

The [capability interface prototype](prototypes/capabilities/README.md) provides a
local interface for discovering, invoking and querying registered capabilities,
initially adapting the existing rule and wake-up prototypes. Its
[native validation results](prototypes/capabilities/NATIVE_RESULTS.md) record
actual-account checks and unchanged enrolled state without broader authority.
The [integrated task milestone](prototypes/capabilities/LIFECYCLE_SPEC.md) adds
bounded task memory, cognition and request/result/acknowledgement routes. Its
[current results](prototypes/capabilities/LIFECYCLE_RESULTS.md) distinguish local
verification, native controls and one independently verified live run with
three actual B visits, two original wake-up claims, one provider submission and
an acknowledged result. This controlled experiment uses a supervisor-authored
workflow and authenticated guest relay; it does not establish general autonomy.
The [Habitat-local controller milestone](prototypes/capabilities/CONTROLLER_RESULTS.md)
moves the finite next-call selection into the guest for the new run path. Its
local substituted controller and independent guest-origin evidence checks pass;
one frozen run also passed actual-account, pinned-BusyBox, real Habitat, real
provider, functional and sealed-source gates. This remains bounded evidence,
not general autonomy.

The [same-outer-boot supervisor recovery results](prototypes/capabilities/RECOVERY_RESULTS.md)
record actual external termination and independent reconstruction of supervisor
processes for the same run/task. Local real-process scenarios cover original
operations, claims, guest identity, release, bounded unknown outcomes, and
terminal replay. A separate integrated Reef run also passed native account,
KVM/Habitat, one real-provider exchange, and independent raw-evidence gates for
the same process-failure scope. Host-reboot and host-loss recovery remain
outside this milestone.

The [review repairs](prototypes/capabilities/REVIEW_REPAIR_RESULTS.md) strengthen
guest reconciliation before dispatch, authority checks before claim consumption,
result acknowledgement, and independent proof verification. The
[subsequent live validation](prototypes/capabilities/REVIEW_REPAIR_LIVE_RESULTS.md)
records 254 passing Linux-native tests with one documented skip, one new
three-Habitat recovery run with ten supervisor kills and one provider submission,
and a passing read-only re-audit of the historical controller proof. The new live
run covered `perform` and `compare`; it did not inject every recovery negative
case into a real Habitat. The subsequent negative controls test bounded
`unknown` outcomes, original operations and refusal to start replacements.

The [native negative-control results](prototypes/capabilities/NATIVE_NEGATIVE_RESULTS.md)
now record three independently audited passes: guest identity mismatch,
unresolved provider recovery, and revocation during the original wait. The
fourth case observed refusal to launch after claim consumption and revocation,
but a provider transport error prevented its required submission. That case
and the original matrix remain failed/partial.

A [separately authorized fresh REVOKED_CLAIM run](prototypes/capabilities/REVOKED_CLAIM_RERUN_RESULTS.md)
then passed all eleven independent native audit gates with one B start, one
provider submission and one original consumed claim. Revocation prevented the
second guest from starting, and terminal replay added no effects. The four
negative-case classes now each have bounded native evidence across the original
three passes and this new pass. The new result preserves the failed history;
it neither establishes the external cause of the earlier TLS failure nor
extends acceptance to host or connector loss.

The [independent terminal-rule milestone](prototypes/capabilities/NATIVE_TERMINAL_RESULTS.md)
adds a separate canonical rule/task binding and native execution profile for
`defer` and `decline`, with one original guest and zero model requests, wake-up
windows, results or acknowledgements per case. A separately authorized fresh
native pair passed all eight independent gates for both choices; its Linux
preflight ran 321 tests, with 320 passing and one skip. Both guests released,
replay added no effects, and scoped cleanup completed. The first failed/partial
matrix and its corrected read-only defer audit remain separately recorded in
the [plan](prototypes/capabilities/NATIVE_TERMINAL_PLAN.md) and results. Across
both matrices, three B starts and zero provider requests occurred. `deferred` is a terminal
decision, not a promise to wake later. The earlier controller run already
completed `sum(17,29) = 46` with its exact acknowledgement.

The parallel [provider diagnostics](prototypes/capabilities/PROVIDER_DIAGNOSTICS.md)
record bounded DNS, TCP, TLS, send and response timings for the existing OpenAI
and DeepSeek senders. OpenAI receives its documented client request-ID header;
DeepSeek retains local correlation only. Local controls add no real provider
request and do not establish the external cause of the historical TLS failure.

The [stopped-Habitat opportunity milestone](prototypes/capabilities/OPPORTUNITY_RESULTS.md)
adds a separately adopted finite wake policy, original-message association and
single-use launch admission. Its [contract](prototypes/capabilities/OPPORTUNITY_SPEC.md)
keeps default delivery separate from wake-up and preserves terminal task
decisions. One separately authorized native run passed all eleven independent
audit gates: B adopted its policy, released, received one original request while
stopped, and woke once to record an independent-rule `declined` decision. The
run used two B starts and zero model requests; replay added no effects. Receipt
and dispatch remained in the same bounded outer coordinator. Detached service
operation, coordinator-process loss and broader task inputs remain separate
scopes.

The [active-guest connector-loss results](REEF_Design_Documents/Connector_Loss_Results.md)
record one same-boot KVM run. The original connector died after B committed its
decision and before the connector sent the first byte of the reply. A replacement
attached to the same running guest and delivered the original receipt. B then read
back its committed decision and exited normally. All eight native audit gates
passed, and an offline audit of the export reproduced the result. The run used
one B start and zero provider requests.

The [coordinator handoff results](REEF_Design_Documents/Opportunity_Handoff_Results.md)
cover three native KVM runs. In each, the receiving coordinator was killed
after the request was durably queued while B was stopped and before a wake
claim existed. A successor recovered the original receipt on the same outer
boot. A valid policy woke B once, and B read the request and declined it.
Revocation or expiry during the outage left B stopped and the task at its
initial version. The three runs used four B starts and zero provider requests.

## Evidence and history

The [unified brain connection prototype](prototypes/brains/README.md) adds
independent authentication, protocol and execution configuration through the
`brains` capability. API credentials and vendor OAuth share the same connection
contract. Local protocol tests cover model HTTP and ACP subprocess adapters,
durable tasks, approval and interruption handling, and conservative recovery.
Its [validation record](prototypes/brains/VALIDATION.md) records 71 passing new
tests and 453 existing regression tests (444 passed and nine skipped). This does
not establish live provider, subscription or native Habitat support.

The [minimal member lifecycle](prototypes/members/README.md) adds creation,
metadata query and first activation for fresh member identities through the
existing capability interface. Its local process profile uses durable admission,
separate private stores and original-operation recovery after coordinator loss.
It includes a local operator CLI and real-process interruption tests. This is
local prototype implementation, not a new native Reef/KVM or provider run.

- Original experimental files, including SQLite databases, rollback journals, logs, JSON records, scripts and evidence ZIPs, are retained without byte changes.
- The [original Markdown archive](REEF_Design_Documents/Historical_Archive/Publication_Originals/README.md) preserves the pre-correction text and a hash baseline for all original files.
- [Historical design snapshots](REEF_Design_Documents/Historical_Archive/README.md) retain earlier decisions and proposals. Use the current reading order above to determine the present design status.
- Historical records include environment identifiers and original timestamps. Those records describe prior experiments; they are not configuration instructions or authorization to operate those environments.

## Local verification

With Python 3.11 or later, run from the project root:

```sh
python -I -B tools/verify_publication.py
```

The verifier checks preserved-source hashes, unchanged original non-Markdown files, H27 evidence manifests and repository document links. It does not rerun experiments or validate external websites. Some archived scripts control remote machines or virtual machines; review their original scope before executing them.
