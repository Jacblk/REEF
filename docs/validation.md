# Validation scope

Moving source files changes their paths and imports. Historical test counts,
source hashes, manifests and live-run verdicts continue to describe the exact
historical sources. They are not evidence that the reorganized source has passed
a new live run. Current verification results belong in the
[migration verification record](migration-verification.md).

| Area | Historical evidence | Scope still unestablished |
| --- | --- | --- |
| Capability sessions | Bounded schema, authorization, original-operation and adapter tests; separate native-account experiment | General authority, arbitrary plugins or production deployment |
| Member lifecycle | Local registration, private initialization, fixed worker and real-process coordinator-loss tests | Per-member OS isolation, native Habitat deployment, continuing autonomous activity or host-loss recovery |
| Brain connections | 71 new tests and 453 existing regression tests recorded at the baseline; HTTP and ACP fixtures and local worker recovery | Live vendor authentication, subscription access, real inference through these adapters or native Habitat support |
| Task lifecycle and recovery | Separate recorded native account, KVM Habitat and provider experiments, with scoped raw-evidence audits | General autonomy, host reboot/loss, combined failures or unattended continuous service |
| Opportunity reception | Scoped stopped-period delivery and pre-claim coordinator handoffs | All after-claim faults, general task inputs and continual dispatch |

The [brain validation record](../reef/brains/VALIDATION.md) retains the original
source digest and exact test outcome breakdown, including skips. Earlier failed
and partial native matrices remain visible in the
[experiment records](../experiments/task_lifecycle/README.md).
The [pinned decision register](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/02_Decision_Register.md#current-evidence-and-remaining-scope)
is the historical evidence index, including connector-loss and coordinator-handoff
scope. A report's PASS never silently broadens its original fault model.

The newer [Codex app-server verification](codex-app-server.md#observed-verification)
records the current adapter and operator CLI checks separately. Its real
handshake and completed OAuth round-trip establish local connectivity and saved
ChatGPT sign-in. A subsequently authorized member run completed one real text
inference, with an exact response check and independent-process lookup of the
same durable operation. Continuing member activity and broader recovery remain
outside that evidence.

The [Reef-owned harness record](reef-agent.md#verification) separately covers
direct Reef OAuth inference, dynamic capability discovery and a completed
multi-step member task whose file output was independently calculated. A prior
unconfirmed model response remains unknown. Deterministic tests cover script
creation/use, revocation, interruption and process-loss recovery; production
isolation, live script/network/installation autonomy and host-loss recovery are
not established by that run.

## Evidence availability

The [synthetic member-memory milestones](member-memory.md#local-acceptance) record
the module and Core/Harness test scope separately from historical counts.
It exercises actual public capabilities and actual fixture model inputs, with
provider and QEMU execution substituted. The second milestone adds revision,
selection, withdrawal, catalog pagination, transactional legacy-store migration,
and dependency invalidation across ordinary context and saved summaries. The
third milestone adds persistent source observations, exact source recovery,
recipient grants, source-epoch pagination and ordered final disclosure. Tests
inspect actual serialized Responses requests through a substituted transport,
exercise changes before and after admission, and check compaction and recovery.
The fourth milestone adds conservative input accounting, ordered optional
omission, output reservation, serialized-request admission and recoverable
required-memory holds. Public Core tests exercise guest-independent maintenance,
explicit adoption and resume, lost repair replies, configured-model repair,
repeated repair before resume, original-effect reconciliation and cumulative
token exhaustion. Backend tests cover repair interruption, unauthorized repair
and original-turn lifecycle behavior. Actual provider request fixtures verify
the enforced output cap and no-send admission failures.
The fifth milestone adds normal completed-turn rebind through Core and the
existing public brain binding contract. Two provider transport fixtures inspect
the new generation's initial selected memory and on-demand reads. They cover
explicit adoption, withheld missing-source judgments, required recipient denial
and smaller-window holds with independent repair. Lifecycle checks cover pending
work, old-generation fencing and replay of the original rebind receipt without
repeating or undoing a later transition. Member identity and Habitat ownership
remain observable across switching and reopen.
Fault tests preserve original-operation evidence and do not resend unknown
requests. Listed commands and test coverage are not a new full-suite result.
They do not establish live inference, real-source verification, complete
information-flow tracking, automatic erasure or host-loss durability. The sixth
milestone's [combined local acceptance record](member-memory-acceptance.md)
separates the complete fixture flow, real subprocess-exit cases, discovery,
static validation and full regression results. Ordinary member activation,
real-source verification and real provider calls remain outside that evidence.

- **Current local checks:** the default checker (required files, retired trees, Markdown links, and import direction) and the product test suite run against this working tree. They establish only their actual platform and fixture scope. The [Linux VM acceptance checklist](linux-acceptance.md) is a separate operator record; these checks do not pass it. Design-blob provenance and the full suite are opt-in: `python -I -B tools/verify_repository.py --provenance` and `python -B tools/run_tests.py --suite all` (or `--suite archive` for legacy experiments, task lifecycle, and auditors). A product edit does not rewrite `experiments/source-layout.json` or require a fetch of `design`. The Monday archive job runs that full gate.
- **Archived in design:** original reports, source manifests and included experiment evidence remain in the pinned design commit at their original paths. A source-link check validates identity and availability in Git, not the experiment's conclusion.
- **External and unavailable:** artifacts listed in the [external evidence index](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/Evidence_Access.md) were not in the baseline repository. This migration does not obtain or independently re-audit them.

Main keeps independent task auditors under `verification/task_lifecycle/`.
Historical proof packages use the auditor and frozen source inventory from their
pinned design revision. Current auditors check the new layout and source inventory;
they are not a compatibility layer for old packages. Changing an auditor or import
path never repairs missing historical raw data or converts partial acceptance into a pass.
