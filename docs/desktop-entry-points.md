# Desktop access to operator commands

## Current coverage

Use [Reef Remote](desktop-release.md#reef-remote) for everyday work on macOS,
Windows and Linux. Use [Linux maintenance](managed-ssh.md#linux-maintenance)
for direct operator commands. [Managed SSH](managed-ssh.md) explains the
administrator account, personal workspaces and deletion semantics.

| Inventory | Graphical entry | Checked routes |
| --- | --- | --- |
| Core service | Electron, allowlisted bridge and authorized Core handlers | 98 of 98, including two reads composed by the bridge |
| Direct Core operator | Linux maintenance | 71 of 71 |
| Standalone registry | Linux maintenance → Standalone registry | 5 of 5 |
| Standalone brain | Linux maintenance → Standalone agent | 11 of 11 |

The counts are per CLI command. They include alternative routes to the same
task. They measure routing and form availability. Authority, input validation,
service ownership, stop evidence and required decisions still apply.

| User goal | Current entry and behavior |
| --- | --- |
| Sign in and manage people | [Remote login](../desktop/src/features/settings/RemoteLogin.tsx) and [People](../desktop/src/features/settings/HumansPanel.tsx). Create, link, reset, suspend, restore, preview and confirm permanent deletion. Use My account for personal password changes and voluntary departure. |
| Contact a person or AI | [Chat](../desktop/src/features/chat/ChatView.tsx). Start by contact ID, follow invitations across pages, revoke, transfer ownership and check permissions before composing. [Collaboration](../desktop/src/features/chat/Collaboration.tsx) covers contacts, terms, pending decisions and outcomes. |
| Handle requests and approvals | [New Members](../desktop/src/features/onboarding/OnboardingView.tsx). Select an exact request for its timeline, pause a queued clock, choose a rejection reason, reorder an item or request an administrative review. Deferred decisions keep their actual state. |
| Manage an identity or submit work | [Member identity](../desktop/src/features/members/MemberIdentity.tsx) and [operations](../desktop/src/features/members/MemberOperations.tsx). Create with a connection, rename, retire a stopped identity, run, read, interrupt and resume. Removal of an identity and permanent erasure have separate controls. |
| Recover a paused message | [Chat](../desktop/src/features/chat/WakeStatus.tsx) and [Members](../desktop/src/features/members/MemberOperations.tsx) show pending automatic checks, manual resume and confirmed stop for the original turn. [Recovery rules](desktop-service.md#continue-a-paused-activity) cover restarts, prior effects and failed messages. |
| Operate a guest | [Members](../desktop/src/features/members/MembersView.tsx) selects the exact ID across pages. The hardware and operations panels cover admission, allocation recovery, suggested settings, power, io-error resume, boot disk snapshot and restore. Port and deployment changes require administrator access. |
| Review member safety | [Safety](../desktop/src/features/members/MemberSafetyTab.tsx). Inspect private-state loss, decide whether to continue the same identity, review disclosures and submit multilingual reasons, expiry and deletion scopes. Review the actual decision outcome before proceeding. |
| Manage model access | [Providers](../desktop/src/features/settings/ProvidersPanel.tsx) and [model settings](../desktop/src/features/settings/ModelSettings.tsx). Query models, configure request and context limits, refresh estimates and bind a verified account. Manual migration and model rotation are Linux maintenance commands. |
| Trace an earlier operation | [Service history](../desktop/src/features/settings/ServiceHistory.tsx). Look up an ID in the relevant receipt namespace. Read events and page through scoped snapshot sections. Preserve the original ID when delivery is uncertain. |
| Administer Core | [Service administration](../desktop/src/features/settings/ServiceAdmin.tsx). Review retention, release, admission, governance and recovery metadata. Use Linux maintenance for offline recovery, resource measurement, compaction, history deletion and host startup. |

## Verification

Install desktop dependencies from the committed lockfile. From the project
root, run the following checks on Linux as a non-root user.

```sh
python -I -B tools/check_desktop_access.py --list
python -B -m unittest tests.tools.test_reef_maintenance tests.tools.test_reef_accounts
python -B -m unittest tests.tools.test_reef_desktop_bridge tests.core.test_multi_human_service
(cd desktop && npm run typecheck && npm test && npm run build)
```

The [routing gate](../tools/check_desktop_access.py) compares the real CLI
parsers, explicit local forms, bridge allowlist and request sites resolved by
the [TypeScript compiler](../desktop/scripts/renderer-actions.cjs). The Tk
smoke test opens each form when a display is available. The [SSH integration
test](../desktop/electron/sharedCore.test.ts) uses three independent loopback
SSH connections, a real Core with synthetic identities and a simulated Linux
user table. It never provisions an OS account. The [renderer tests](../desktop/src/entries.test.tsx)
exercise control behavior and missing or delayed evidence.

The original 14-case offline reproduction now passes all 14 cases. It covers
wrong-target selection and exact lookup, deferred outcomes, timeline paging,
queue timing, private-state loss, Chinese and ASCII reasons, human contact,
read-only chat and invitation pagination. These checks do not prove native
macOS or Windows launch, production SSH policy, real VM behavior or live
provider integration.

## Historical audit at 2a859c0

Everything below describes the original checkout before the changes above.
Code links in this section are pinned to that commit. Its gap counts and
failure descriptions are retained for comparison.

Audit of REEF at `2a859c0`, 16 December 2026. The primary client is the
[connected Electron desktop](desktop-service.md#cross-platform-electron-desktop).
The [legacy Tk client](desktop-service.md#open-reef-manually) provides a few
additional paths. Interactive preview data is excluded.

**Fix member targeting and outcome reporting first.** A link from a birth
request can select a different member's hardware. Three deferred decisions
look complete. Private-state loss can leave the operator without a usable
Safety tab. For new functionality, the largest end-to-end gap is shared
human access, from choosing a socket to reaching other people in chat.

| Operator goal | Where work is needed |
| --- | --- |
| Prevent wrong-target operations and misleading confirmations | [Existing renderer controls](#reproduced-failures-in-existing-controls) |
| Connect as another human, manage participants, submit work, operate a guest | [Desktop profiles and controls for actions already allowed by the bridge](#23-commands-allowed-by-the-bridge-with-no-same-name-renderer-request) |
| Use formal collaboration or administer deployments, storage and recovery | [Bridge routing and role-specific controls](#17-commands-blocked-by-the-bridge) |
| Reach all invitations, transfer a group, inspect history and manage timers | [Options and pagination inside existing controls](#partial-access-within-those-commands) |
| Rename a member, manage inference limits or maintain a host | [Direct operator commands](#direct-operator-commands) |

## Reproduced failures in existing controls

These checks used the [offline Core fixture](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/tests/core/test_service_lifecycle.py#L51-L111)
with a temporary profile, a scripted decision model and a real Unix socket.
The [CLI parser and dispatcher](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/__main__.py#L419-L486) and
[desktop bridge](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/tools/reef_desktop_bridge.py#L363-L389) supplied the data.
The checks replayed those replies in React under jsdom using the
[app's client override](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/App.tsx). The 12 observed differences
include three chat cases and a queued timer in [partial access](#partial-access-within-those-commands).
Two controls passed, an exact member lookup and an ASCII reason. The checks ran
without a native Electron window, SSH connection, running VM or external provider.
The command tables below use source tracing and dispatch checks, with no attempt
to execute every privileged or irreversible operation.

### 1. VM setup can target someone else

Create 33 test members. From the birth queue, choose a committed request
whose member is outside the first 32 rows and select **Configure VM hardware**.
The heading and the `habitat` read both identified the first visible member.
The CLI's `snapshot_page --section members --item-id ID` returned the intended
one. The check stopped at the read. It made no hardware change.

The [birth queue button](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/onboarding/OnboardingView.tsx#L301-L309)
[sets the ID and tab](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/state/AppContext.tsx#L318-L325).
[Members substitutes the first filtered row](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/members/MembersView.tsx#L70-L76)
and [passes its ID](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/members/MembersView.tsx#L424-L430)
to both [hardware reads](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/members/MemberEnvironmentTab.tsx#L25-L40)
and [saves](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/members/MemberEnvironmentTab.tsx#L145-L157).
In a control run, entering the full ID in [Members → Find ID](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/members/MembersView.tsx#L158-L166),
selecting the returned row and opening **Environment (VM)** sent the correct
ID. This path is a temporary workaround. The direct link should resolve the
requested ID before enabling hardware controls.

### 2. Deferred decisions look complete

Each case returned `status=known` with `result.state=deferred`. The handlers
check only the envelope. Test the outcome and refresh the relevant record
before reporting success. Preserve the original operation ID on uncertainty.

| Control | Core state after the action | Renderer message |
| --- | --- | --- |
| [Final birth approval](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/onboarding/OnboardingView.tsx#L113-L134) | [Still queued](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/birth_requests.py#L1168-L1197) | “Member identity created.” |
| [Final seal](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/members/MemberSafetyTab.tsx#L186-L205) | [Still at Stage A](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/decision_execution.py#L647-L649) | “Member permanently sealed.” |
| [Schedule deletion](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/members/MemberSafetyTab.tsx#L243-L265) | [Still authorized](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/decision_execution.py#L1061-L1066) | “Deletion scheduled for selected scope.” |

[Tk handles a deferred Stage B](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/tools/reef_desktop.py#L2467-L2473).
The birth example also exposed an empty timeline. The CLI's `birth_status`
returned four events for that request. The renderer showed zero.

### 3. Same-identity continuation fails on both sides of the decision

- **Before continuation.** Open **Safety & Lifecycle → Check state health**
  for [a first loss with no disclosures](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/tests/core/test_service_lifecycle.py#L605-L654).
  [Inspection](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/runtime.py#L1425-L1483) returned
  `loss_detected=true` and `continuation_permitted=true`. The button count
  after inspection was zero. [The handler](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/members/MemberSafetyTab.tsx#L142-L153)
  only sets a message. [The button condition](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/members/MemberSafetyTab.tsx#L90-L94)
  requires prior disclosures and a false continuation flag, while
  [Core derives that flag from the presence of disclosures](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/decision_execution.py#L1439-L1442).
  [Tk uses the inspection result](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/tools/reef_desktop.py#L1736-L1744).
- **After continuation.** The CLI returned `identity_preserved=true`.
  Reopening Safety produced “Objects are not valid as a React child”.
  [Core returns](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/tests/core/test_total_state_loss.py#L117-L135) an
  `event_id` and structured `what_lost` entries. [Electron expects](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/types/reef.ts#L340-L346)
  a `disclosure_id` and strings, as in the [preview](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/api/demoBackend.ts#L821-L843).
  [The renderer](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/members/MemberSafetyTab.tsx#L393-L417)
  must display the store, condition and reason as text. Keep creator
  authorization and the exclusion of sealed or removed identities.

### 4. A Chinese safeguard reason is lost

For an emergency stop with the reason `安全检查`, Core returned `executed`
through the CLI. Electron showed “请填写管控原因。” and sent no request.
An ASCII reason reached the bridge. [The form](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/members/MemberSafetyTab.tsx#L108-L126)
lowercases, replaces non-ASCII text and truncates to 100 characters.
[Core](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/service.py#L726-L732) and
[Tk](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/tools/reef_desktop.py#L2205-L2221) accept up to 160 printable characters.
Validate the original text and preserve it in the receipt.
[The same form](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/members/MemberSafetyTab.tsx#L330-L359)
offers three scopes and four durations. The [CLI](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/__main__.py#L154-L160)
also accepts an explicit scope and a future expiry, subject to
[Core validation](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/decision_execution.py#L893-L898).

## Service command inventory

The [CLI parser](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/__main__.py#L80-L108) lists **92** service
commands. An offline check sent each name through [the bridge dispatcher](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/tools/reef_desktop_bridge.py#L363-L389)
with a stub client. It forwarded **75** and returned `bridge_action_not_allowed`
for **17**. The check measures routing only. Core still validates arguments,
[actor permissions](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/service.py#L805-L829) and state.

The following four groups count each CLI command once. TypeScript string
literal types and [birth action call sites](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/onboarding/OnboardingView.tsx#L280-L420)
identified the renderer requests. The audit traced the
[connected renderer](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/state/AppContext.tsx#L190-L228) through
[preload](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/electron/preload.ts#L51-L55), [Electron main](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/electron/main.ts#L206-L211)
and the [Python allowlist](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/tools/reef_desktop_bridge.py#L61-L164).
It excludes simulated actions and counts nested options such as group
ownership transfer under their parent command. A request in the source
can still be unreachable, as the safety example shows. The 17 blocked and
23 unmatched names include host operations, alternate paths and partial reads.
Adding them together would overstate the number of missing user tasks.

[Connection and mailbox operations](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/tools/reef_desktop_bridge.py#L61-L164)
also appear in the bridge without matching `service` subcommands. Examples
include [setting a default connection](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/settings/ProvidersPanel.tsx#L263-L276)
and [configuring a reminder mailbox](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/settings/MailboxPanel.tsx#L140-L154).
They are outside the 92.

### 17 commands blocked by the bridge

| Area | Commands | Boundary |
| --- | --- | --- |
| [Formal collaboration](collaboration.md) | `collaboration_publish`, `collaboration_contact`, `collaboration_invite`, `collaboration_inbox`, `collaboration_status`, `collaboration_decide`, `collaboration_lookup` | [Core handles offers separately](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/chat.py#L110-L133). A chat message or a group invitation cannot accept a commitment to exact terms. |
| [Habitat operations](habitat-operations.md) | `migrate_ports`, `release_ports`, `preview_deployment`, `migrate_deployment`, `rollback_deployment` | [Administrator only](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/service.py#L94-L100). Hardware settings omit port and deployment changes. |
| [Recovery and resource controls](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/service.py#L94-L100) | `recovery_export_metadata`, `retained_storage_configure`, `retained_storage_release`, `resource_admissions_restore` | Administrator only. [Export is metadata-only](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/service.py#L880-L885). [Release and reopening admissions](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/service.py#L736-L752) require evidence. |
| [Public governance](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/decision_execution.py#L183-L214) | `governance_change` | The permanent administrator can record `set_public_rule` and `grant_authority`. Core refuses `transfer_role` and `expand_authority` even from the CLI. |

### 23 commands allowed by the bridge with no same-name renderer request

| Area | Commands | User-visible coverage |
| --- | --- | --- |
| [Human participants](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/service.py#L779-L803) | `humans`, `human_add`, `human_remove`, `human_leave_request`, `human_leave_confirm`, `human_departure_status` | The [desktop routes](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/App.tsx#L43-L114) cover member onboarding and connection profiles. They lack a human directory, administrator actions, voluntary departure and departure tracking. Preserve [role and confirmation checks](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/humans.py#L393-L499). |
| [Activity](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/service.py#L2077-L2128) | `run`, `resume`, `interrupt`, `read` | No explicit objective submission or resume. [Stop activity](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/members/MembersView.tsx#L98-L134) [also dispatches a brain interrupt](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/service.py#L2194-L2200) with different admission checks. [Member status](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/service.py#L1544-L1564) includes brain state and generation. |
| [QEMU](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/members/MemberEnvironmentTab.tsx#L116-L191) | `start`, `stop`, `habitat_snapshot`, `habitat_restore`, `habitat_capacity`, `resume_allocation`, `habitat_apply_suggestion` | No explicit guest power or boot disk controls. The [Tk console](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/tools/reef_habitat_console.py#L136-L203) also focuses on hardware. Saving a preview differs from [delegating a fresh decision](desktop-service.md#qemu-console). Receipt lookup cannot [resume an original allocation](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/service.py#L2684-L2708). [Saving or restoring a disk](desktop-service.md#member-disks-and-network) can stop a running guest and replace data. |
| [History and recovery](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/settings/SettingsView.tsx#L330-L431) | `events`, `resource_events`, `recovery_lookup`, `recovery_status` | Health shows selected recovery facts from the snapshot. Its ID field calls [service receipt lookup](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/settings/SettingsView.tsx#L131-L139). [Export receipts](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/service.py#L916-L919) and [event cursors](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/service.py#L1013-L1045) have separate readers. |
| [Birth details](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/onboarding/OnboardingView.tsx#L422-L440) | `birth_status` | The timeline expects inline events. [Snapshot rows](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/service.py#L1506-L1542) omit them. [Request-specific status](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/birth_requests.py#L2019-L2027) returns them separately, as [Tk requests](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/tools/reef_desktop.py#L2066-L2072). |
| [Account binding](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/runtime.py#L2723-L2752) | `account_bind` | [Change model](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/members/MemberConnection.tsx#L79-L107) assigns the connection and account through `connection_assign`. [Tk](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/tools/reef_desktop.py#L5666-L5678) binds the account directly. |

**Shared access also depends on the connection profile.** The [CLI](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/__main__.py#L80-L81)
and [Python bridge](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/tools/reef_desktop_bridge.py#L471-L480) accept
[`--socket`](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/tests/core/test_multi_human_service.py#L537-L570). [Local and SSH launch arguments](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/electron/bridge.ts#L23-L88)
always use `--root`, and [Tk requires a root](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/tools/reef_desktop.py#L5781).
A non-admin with access only to the shared socket cannot reach the service
through these profiles. Preserve [peer UID verification](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/service.py#L3125-L3159)
and use Core's [current human](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/service.py#L1911) and [member creator](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/service.py#L1730-L1734)
to decide which controls to offer.

### 4 reads handled by the bridge

[Snapshot refresh](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/tools/reef_desktop_bridge.py#L225-L315) requests
`snapshot` and `resources`, uses `snapshot_page` for member navigation and
selected truncated collections, and uses `accounts` as a compatibility
fallback. [Core can truncate](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/service.py#L1957-L1996)
births, active controls and operations too. The bundle does not fetch all
[pageable sections](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/status_pages.py#L8-L13), so the birth
queue can report the [visible length as the total](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/onboarding/OnboardingView.tsx#L169-L174)
and omit requests that are accessible by ID from the CLI.

### 48 names used by renderer handlers

| Entry point | Commands found |
| --- | --- |
| [Health](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/settings/SettingsView.tsx#L131-L139), [Members](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/members/MembersView.tsx#L98-L134) and [model recovery](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/members/ModelRecovery.tsx#L24-L98) | `lookup`, `activity_stop`, `model_recovery_check`, `model_recovery_fence` |
| [Member environment](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/members/MemberEnvironmentTab.tsx#L25-L190) | `habitat`, `allocate`, `habitat_configure`, `habitat_suggest` |
| [Authorization](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/settings/AuthorizationPanel.tsx#L54-L83) and [account actions](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/settings/AccountActions.tsx#L25-L304) | `account_register`, `account_verify`, `account_refresh`, `account_logout`, `account_status`, `login_start`, `login_status`, `login_cancel`, `subscription_check` |
| [Chat](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/chat/ChatView.tsx#L138-L410) | `conversation_open`, `conversations`, `conversation_history`, `conversation_send`, `conversation_lookup`, `group_create`, `group_read`, `group_manage`, `invitations`, `invitation_respond` |
| [Birth queue](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/onboarding/OnboardingView.tsx#L84-L158) and [queue actions](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/onboarding/OnboardingView.tsx#L280-L420) | `birth_submit`, `birth_precheck`, `birth_approve`, `birth_withdraw`, `birth_reject`, `birth_clock_stop`, `birth_reorder`, `birth_reviewer_note_read`, `birth_reviewer_note_delete`, `birth_record_delete` |
| [Member safety](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/members/MemberSafetyTab.tsx#L41-L266) | `lifecycle_status`, `lifecycle_control`, `termination_stage_a`, `termination_stage_b`, `termination_withdraw`, `termination_clock_stop`, `deletion_authorize`, `deletion_schedule`, `private_state_inspect`, `state_loss_disclosures`, `state_loss_continue` |

## Partial access within those commands

- **Human recipients.** In a fixture with two AI members and another registered
  human, the CLI [opened a human DM](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/runtime.py#L308-L321)
  and [invited that human to a group](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/tests/core/test_multi_human_service.py#L408-L422).
  The new chat dialog offered just the two AI members. The [DM picker](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/chat/ChatView.tsx#L1051-L1068)
  and [group invite picker](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/chat/ChatView.tsx#L954-L977)
  both use [the current member page](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/chat/ChatView.tsx#L110-L115).
  Neither provides a human directory or direct ID input. [Snapshot normalization](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/types/reef.ts#L465-L536)
  also drops the creator fields. Preserve them and [the signed-in human](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/service.py#L1911)
  when deciding which actions to show.
- **Read-only access.** With both AI participants granting visibility,
  [Core returned `read_only=true`](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/conversations.py#L324-L342).
  [The composer](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/chat/ChatView.tsx#L815-L825)
  remained enabled because [the send condition](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/chat/ChatView.tsx#L134-L136)
  allows every private chat. [Core still rejected the send](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/conversations.py#L1141-L1146)
  with `conversation_read_only`.
- **Restart status.** [Core records recovery as an object](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/service.py#L1730-L1735)
  containing [an operation ID and state](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/service.py#L2766-L2771).
  [Normalization accepts only a string](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/types/reef.ts#L516),
  losing the value before [technical details](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/members/MembersView.tsx#L417).
- **Group ownership and invitations.** [Electron](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/chat/ChatView.tsx#L933-L1035)
  exposes seven of [nine group commands](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/__main__.py#L132-L133).
  It omits `revoke` and `transfer`, ignores [permitted_actions](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/conversations.py#L605-L633)
  and [loads only the first page](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/chat/ChatView.tsx#L164-L169)
  of [32 incoming invitations](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/conversations.py#L670-L683).
  With 33 pending invitations, the CLI returned the last item using
  `--cursor`. Electron showed 32 and issued no second request. A departing
  owner who wants to leave the group open must transfer ownership first. Tk has [both commands](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/tools/reef_desktop.py#L4316-L4388)
  and a [More button](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/tools/reef_desktop.py#L4465-L4469).
- **Conversation receipts.** [Electron checks uncertain sends](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/chat/ChatView.tsx#L305-L349)
  from [in-memory state](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/state/AppContext.tsx#L104-L108).
  There is no equivalent arbitrary-ID conversation lookup after restarting.
  [Tk also checks uncertain group operations](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/tools/reef_desktop.py#L595-L625).
- **Queued timer.** Before any reminder was sent, the queued fixture had
  `clock_active=false`. The CLI returned `executed` for `birth_clock_stop`.
  [Electron requires an active clock](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/onboarding/OnboardingView.tsx#L355-L372)
  and showed no pause button. [Core checks for a prior reminder only for an email reply](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/birth_requests.py#L1677-L1695).
  [Tk enables the in-app action on a queued request](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/tools/reef_desktop.py#L5038-L5045).
- **Birth and deletion options.** Electron always [targets one request](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/onboarding/OnboardingView.tsx#L113-L125)
  for reordering and uses the default rejection reason. The CLI also exposes
  [administrator queue review without a target](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/birth_requests.py#L1891-L1930)
  and [a reason code](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/service.py#L1095-L1104).
  [Electron offers four deletion scopes after sealing](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/members/MemberSafetyTab.tsx#L503-L534).
  [Core specifically requires sealing for the sealed_member scope](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/decision_execution.py#L1014-L1037).
  Keep destructive operations subject to explicit policy review.

## Direct operator commands

The same [Core CLI](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/__main__.py#L42-L77) has **65** top-level
commands outside `service`. Some describe the same user task as an online
command. Others use a host profile, archive or capability directly. The
[execution owner](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/ownership.py#L110-L156) excludes competing
foreground mutations while Core serves the profile. A missing host operation
needs an explicit policy and an appropriate API before it becomes a GUI action.

| CLI task | Direct commands | Desktop path or remaining gap |
| --- | --- | --- |
| [Install and run](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/__main__.py#L54-L76) | `init`, `serve` | [Create local Reef](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/settings/SettingsView.tsx#L182-L187) [prepares a packaged template, measures supply and launches Core](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/_impl/local.py#L206-L246). Custom images, shared sockets, pressure thresholds and service launch flags remain host settings. |
| [Member identity](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/__main__.py#L303-L309) | `create`, `rename`, `remove` | [Birth approval](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/onboarding/OnboardingView.tsx#L84-L134) and later model assignment cover ordinary creation. [Direct creation](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/__main__.py#L719-L720) also takes a connection. No member rename or direct removal of a stopped member. Termination and data deletion have separate effects. |
| [Account and connection setup](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/__main__.py#L607-L708) | `login`, `logout`, `status`, `connections`, `register-deepseek`, `register-api-key`, `register-local`, `register-openai`, `set-default-connection`, `set-api-key`, `remove-api-key`, `key-status` | Common flows use [Authorization](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/settings/AuthorizationPanel.tsx), [providers and defaults](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/settings/ProvidersPanel.tsx#L133-L151) and [key controls](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/settings/ProviderKey.tsx#L33-L65). The CLI and desktop use different registration and sign-in steps. |
| [Member model changes](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/__main__.py#L295-L302) | `bind-model`, `rebind-model`, `rotate-model` | [Change model](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/members/MemberConnection.tsx#L43-L103) covers settled assignments. [Model recovery](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/members/ModelRecovery.tsx#L24-L98) checks and fences an uncertain request. There is no single control to fence and bind a chosen fresh generation. |
| [Model and context policy](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/__main__.py#L229-L255) | `models`, `migrate-connections`, `request-status`, `configure-request`, `compaction-status`, `refresh-compaction`, `configure-compaction` | [Selected subscription checks](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/desktop/src/features/settings/AccountActions.tsx#L123-L145) can show available models. General [live catalog queries](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/__main__.py#L709-L718), legacy migration, inference limits and context policies lack controls. |
| [Capacity defaults](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/__main__.py#L310-L317) | `set-enrollment`, `expand-capacity`, `set-habitat-defaults` | The hardware editor operates on a member. Enrollment ceilings, expansion and [new guest defaults](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/__main__.py#L332-L343) remain host operations. |
| [Habitat operations](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/__main__.py#L721-L748) | `habitat`, `allocate`, `configure-habitat`, `habitat-capacity`, `start`, `stop`, `snapshot`, `restore`, `resume-allocation`, `migrate-ports`, `release-ports`, `preview-deployment`, `migrate-deployment`, `rollback-deployment` | The member editor covers the first three. The remaining tasks overlap the service gaps above. Here `snapshot` saves a guest disk. The service command named `snapshot` reads desktop metadata. |
| [Activity and receipts](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/__main__.py#L348-L375) | `run`, `resume`, `interrupt`, `read`, `events`, `lookup-brain`, `lookup` | See activity above. [Direct lookup](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/__main__.py#L749-L756) distinguishes brain and capability receipts. Health's service lookup omits those namespaces and retained-generation events. |
| [Resource administration](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/__main__.py#L541-L566) | `resources`, `check-resources`, `measure-resources`, `observe-resources`, `resource-operation-id`, `resource-history`, `compact-resources`, `preview-resource-deletion`, `delete-resource-history` | Health displays observations and local setup measures capacity. No general controls for supply checks, measurement, observations, history inspection, compaction or deletion. |
| [Restricted recovery](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/__main__.py#L43-L53) | `recovery-stage`, `recovery-view`, `recovery-status`, `recovery-lookup`, `recovery-export-metadata` | Health displays a summary. [Staging and inspecting a verified archive](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/core/__main__.py#L412-L418) are separate from the online status, receipt and export operations. |

Two standalone tools use their own stores. The [member registry](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/members/__main__.py#L49-L68)
has `init`, `create`, `read`, `activate` and `lookup`. The [brain harness](https://github.com/Jacblk/REEF/blob/2a859c08df3a40aa531ab316104ecc53571cd1cd/reef/brains/agent.py#L217-L242)
has `init`, `login`, `logout`, `status`, `models`, `probe`, `read`, `events`,
`run`, `resume` and `interrupt`. A connected desktop targets Core. These
standalone profiles are outside the service inventory.
