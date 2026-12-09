# System-browser account sign-in (optional OpenAI OAuth)

Stage 2 adds an Accounts page to the [local desktop](desktop-service.md) for
managing optional OpenAI OAuth accounts alongside multi-provider API-key and
local loopback connections (see
[model connections and authentication](model-authentication.md)).
**Sign in with OpenAI OAuth** opens the normal system browser in the local
graphical session. Core owns the callback and validates the result. Opening the
browser does not establish a saved account or permission to make a model
request.

This implements the second stage of the accepted
[implementation plan](https://chatgpt.com/space/page_5e07833545bc81919026a0987551014f),
starting from merged Stage 1 commit `4e7d25c`. The subsequent
[activity admission slice](activity-admission.md) adds account-wide ownership,
resource evidence and guarded allocation. Provider-side included-only controls
and the 15% experiment still need independent real-route verification. Sign-in
does not add paid API fallback, chat sending, or automatic member activity.

## Local use

1. Connect the desktop to the existing Core service and open Accounts.
2. Select the existing OAuth registration or register a separately labeled
   account. Registration alone neither opens a browser nor changes member
   routing.
3. For an existing working credential, use **Check saved account** to record its
   verified identity without signing in again. For a new or expired session,
   use **Sign in with OpenAI OAuth** and complete the normal browser flow.
4. Wait for Core to report success. Browser launch, callback arrival and a
   successful credential exchange are separate observations.
5. Select an OpenAI OAuth member and explicitly bind it to the verified
   registration. A stale binding version, active turn or unresolved work refuses
   this change. API-key and local loopback (`auth_method="none"`) members use
   their connection configuration directly and do not require browser sign-in.

The desktop offers Open browser and Copy sign-in link if launch fails. Copy only
to a browser running on the same Reef machine. The public entry link contains a
short-lived attempt nonce; the real authorization URL can contain an ID-token
hint and stays inside Core. Neither link is placed in ordinary snapshots,
events, or persisted service receipts. Do not include a copied link in support
reports. Browser profiles and saved website passwords remain browser-managed;
Reef does not copy them into its credential stores.

The console entry now uses Openbox and a managed, maximized Reef window so the
browser can receive focus and be switched alongside Reef. Its operating-system
prerequisites are Python Tk, Xorg, startx, xauth, Openbox, and a graphical system
browser with an HTTP URL handler. Install the distribution's supported packages
and configure the user's normal browser before native acceptance. The launchers
do not install software. An existing graphical desktop can run Reef directly
without launching a second window manager.

The console-launched graphical session ends when its Reef desktop closes; Core
is a separate system service and keeps running. SSH admission and ordinary
terminal entry remain excluded. Core startup, snapshots and reconnect do not
launch browsers, renew credentials, or submit model requests.

## Login ownership and recovery

The service records a mutation ID before accepting a login. The attempt owner
retains its callback listener and pending state independently of the UI. Each
registration allows one pending attempt. The default callback lifetime is five
minutes. States are `starting`, `waiting`, `succeeded`, `cancelled`, `timed_out`,
`failed`, and `unknown`.

Cancellation names the original attempt. It fences credential commitment and
wakes a waiting callback. A cancellation that loses to completed commitment
cannot report that saved credentials were rolled back. Denial, identity mismatch,
timeout and cancellation preserve the previous valid credential. They do not
sign out the existing account. A delayed cancellation never targets a newer
attempt. Closing the desktop does not cancel sign-in; graceful Core shutdown
cancels pending attempts, while process death recovers them as unknown without
reopening a browser or repeating a code exchange.

Account verification and explicit refresh use background service receipts so
credential-lock waits do not block status or stop commands. Refresh reuses the
existing protected rotation lock and does not execute a member task. A lost
refresh acknowledgment is queried by its original ID; it is not automatically
repeated. The existing [maintenance timer](core-habitats.md#scheduled-oauth-maintenance)
still addresses the original OAuth profile. This stage does not install a timer
for additional registrations.

## Account identity and routing

OAuth account registrations start empty until an operator registers one
explicitly (`account_register`). Members start with no OAuth account binding
(`state: "unbound"`); API-key and local no-auth members do not need an OAuth
account, while OpenAI OAuth members bind an explicit verified registration.
Registration metadata is separate from model connections, member identity and
credentials. Each registration uses its own owner-private credential directory
under `accounts/<account_id>` and preserves the Core host's OAuth host
identifier.

After validating saved provider identity, Core derives a canonical `account_ref`
from issuer and subject. Repeated registrations of that identity share this
reference for accounting and whole-turn ownership. Their issued
client IDs and token sets remain separate; Core never silently switches the
selected registration's workspace or credentials. The canonical reference is
conservative identity grouping, not proof that two grants cover the same
workspace or have equal allowance.

Each member has one effective account binding and version. Multiple members can
select the same registration. A human-controlled change records the old binding
and brain generation, advances the settled brain binding when necessary, and
preserves member identity and original operations. A pending binding intent
blocks member dispatch. Repeating the same binding operation with identical
arguments can finish that local configuration transition after a lost receipt;
it cannot replay model or guest work. Every model step checks the effective
account and binding version. Run/resume service receipts retain the account
attribution accepted for the original activity, including after recovery.

`verified` means a saved identity was validated. It does not mean the grant is
currently unexpired, a request will be admitted, or subscription quota remains.
Normal account snapshots read local metadata without contacting OAuth or the
provider. The activity ledger uses the canonical reference for member-turn
exclusivity, while provider evidence remains separately verified.

## Protected command interface

All examples run from the project root. IDs are 32 lowercase hexadecimal
characters; assign each new mutation its own ID and retain it for lookup.

| Service action | Required arguments | Result |
| --- | --- | --- |
| `accounts` | Optional `cursor` (empty for first page) | Up to 32 registrations, their member bindings, and `next_cursor` |
| `account_register` | `alias`, `operation_id` | A new unverified registration; exact repeats return the original result |
| `account_verify` | `account_id`, `operation_id` | Background receipt for checking a saved identity |
| `account_refresh` | `account_id`, `operation_id` | Background receipt for explicit token maintenance |
| `account_bind` | `member_id`, `account_id`, `expected_version`, `operation_id` | Durable binding result or explicit refusal/uncertainty |
| `login_start` | `account_id`, `operation_id` | The original login attempt |
| `login_status` | `operation_id` | Attempt state and, while waiting, its in-memory public entry link |
| `login_cancel` | `operation_id`, `target_operation_id` | The target attempt and the original cancellation ID |
| `lookup` | `operation_id` | Safe service receipt, without a browser link or credentials |

```sh
python -B -m reef.core --root "$REEF_CORE_ROOT" service accounts
python -B -m reef.core --root "$REEF_CORE_ROOT" service account_register \
  --alias "Research account" --operation-id "$REGISTER_OPERATION_ID"
python -B -m reef.core --root "$REEF_CORE_ROOT" service account_verify \
  --account "$ACCOUNT_ID" --operation-id "$VERIFY_OPERATION_ID"
python -B -m reef.core --root "$REEF_CORE_ROOT" service lookup \
  --operation-id "$VERIFY_OPERATION_ID"
python -B -m reef.core --root "$REEF_CORE_ROOT" service account_bind \
  --member "$MEMBER_ID" --account "$ACCOUNT_ID" --expected-version 0 \
  --operation-id "$BIND_OPERATION_ID"
```

Account metadata has a finite 2 MiB storage budget and at most 128 registrations.
Login/cancellation journals retain up to 1,024 original IDs each within a 4 MiB
database. Exhaustion refuses new commands instead of discarding unresolved
evidence. These are local control-storage limits, not model-use allowances.

Snapshots fit the 128 KiB transport frame. They expose operation metadata, with
details retained through `lookup`, and prioritize active login attempts over a
recent terminal-state window. Any omitted collection items are disclosed through
`snapshot_truncated` with `available_in_window` and `returned` counts. These are
window counts, not total history. The desktop retrieves omitted account entries
through bounded account pages and labels any remaining status-window truncation.

## Verification boundary

Offline tests cover duplicate requests, denied/mismatched authorization, cancellation
versus credential commitment, timeout, process death without replay, credential
isolation, binding-version checks, old task attribution, and selected-account
routing. Tk tests exercise the visible actions with controlled service and
browser dependencies. No test performs real provider inference or installs a
service, browser, window manager, or login hook.

Native Linux acceptance remains separate: complete an authorized browser login,
reopen the UI and Core, verify persisted bindings, exercise browser focus and
missing-browser recovery, and make a separately authorized bounded model request.
Do not count a fixture pass as proof of live provider acceptance or allowance
enforcement.

Protocol sources: [OpenAI registration and sign-in](https://developers.openai.com/siwc/token-sharing-open-source/sign-in),
[account and session separation](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions),
[RFC 8252 native-app OAuth](https://www.rfc-editor.org/rfc/rfc8252), and
[Openbox session setup](https://openbox.org/help/Getting_started).
