# Subscription account sign-in

The [desktop](desktop-service.md) groups subscription accounts under
**Settings & System → Authorization center**. API keys and local models can
be used independently. For GitHub Copilot, see the
[optional device sign-in instructions](model-authentication.md#optional-github-copilot-adapter-on-linux).
The following browser callback instructions apply to OpenAI.

**Sign in via browser** opens the normal system browser in the local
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

1. Connect the desktop to the existing Core service and open the authorization center.
2. Select the existing OAuth registration or register a separately labeled
   account. Registration alone neither opens a browser nor changes member
   routing.
3. For an existing working credential, use **Verify saved account** to record its
   verified identity without signing in again. For a new or expired session,
   use **Sign in via browser** and complete the normal browser flow.
4. Wait for Core to report success. Browser launch, callback arrival and a
   successful credential exchange are separate observations.
5. In **Members**, open the member overview and select **Change model**.
   Choose the subscription connection and a verified registration. A stale binding version, active turn or unresolved work refuses
   this change. API-key and local loopback (`auth_method="none"`) members use
   their connection configuration directly and do not require browser sign-in.

The desktop offers Open browser and Copy sign-in link if launch fails. Copy only
to a browser running on the same Reef machine. The public entry link contains a
short-lived attempt nonce; the real authorization URL can contain an ID-token
hint and stays inside Core. Neither link is placed in ordinary snapshots,
events, or persisted service receipts. Do not include a copied link in support
reports. Browser profiles and saved website passwords remain browser-managed;
Reef does not copy them into its credential stores.

[Open Reef manually](desktop-service.md#open-reef-manually) on the host
or inside a remote desktop. Use a graphical browser and HTTP URL handler
in that session. Closing Reef leaves a normal desktop and Core running.
Only the optional standalone tty1 session closes its own Openbox window
manager when Reef exits.

With `ssh -X`, the forwarded window does not launch a host browser. The
sign-in link points to the Reef host's loopback address. Use a browser in
the host desktop or its remote desktop session for sign-in. Core startup,
snapshots and reconnect do not launch browsers, renew credentials or submit
model requests.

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
account. Each subscription connection requires a verified registration for
its own provider.
Registration metadata is separate from model connections, member identity and
credentials. Each registration uses its own owner-private credential directory
under `accounts/<account_id>` and preserves the Core host's OAuth host
identifier.

For OpenAI, after validating the saved identity, Core derives a canonical
`account_ref` from issuer and subject. Repeated registrations of that identity share this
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

For `connection_assign`, the service journals the non-secret selection before
updating the account registry. At startup and on lookup, it checks the original
request against the registry receipt. A completed change can recover its
result without issuing a second change. A missing registry intent proves
the change was never applied only if both the binding version and brain
generation still match the original selection and no binding is pending.
If the state is still uncertain, keep the operation ID and parameters for
**Check original change**.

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
| `accounts` | Optional `cursor` (empty for first page) | Up to 32 registrations and 32 bindings per page, counts and `next_cursor` |
| `subscription_check` | `account_id` | Check the verified account against its [configured subscription evidence](activity-admission.md#subscription-evidence-during-service) |
| `account_register` | `alias`, `operation_id`, optional `provider` | Registers OpenAI by default or `GitHub-Copilot` when enabled. Exact repeats return the original result |
| `account_verify` | `account_id`, `operation_id` | Background receipt for checking a saved identity |
| `account_refresh` | `account_id`, `operation_id` | Background receipt for explicit token maintenance |
| `account_bind` | `member_id`, `account_id`, `expected_version`, `operation_id` | Durable binding result or explicit refusal/uncertainty |
| `connection_assign` | `member_id`, `connection_id`, `expected_generation`, `expected_version`, `operation_id`, subscription `account_id` | Assign a connection and its account together. Continue an interrupted change only with the same parameters and original ID |
| `login_start` | `account_id`, `operation_id`, `allow_plaintext=true` only for Copilot | The original login attempt |
| `login_status` | `operation_id` | Attempt state and, while waiting, its in-memory public entry link or device challenge |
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

Core no longer counts cumulative registrations, sign-ins or cancellations
against fixed file sizes or record counts. Live registrations, bindings and
unresolved operations stay in the current account file. Core moves durable
final results into the private `account-history.sqlite3` archive with lossless
compression. Keep both files together. A missing or mismatched archive cannot
justify a replacement registration or binding. The login database likewise
keeps unresolved attempts and moves settled results into `login_receipts`.
Lookup by the original operation ID works across the move. Preserve existing
stores before upgrading. Older code cannot safely manage this layout.

New work must leave measured space for cancellation, binding completion and
recovery. Under pressure, look up the original ID and free storage if needed.
The reserve does not guarantee writes to a full or failed device. A lost
reply is not permission to launch another browser or repeat a credential
change. A confirmed durable local intent can finish under its original ID.

The [status pages](desktop-service.md#status-pages-and-original-identifiers)
keep each reply within 128 KiB. They prioritize pending attempts, distinguish
totals from recent windows and omit credentials and browser links. Use
`login_status` for the original pending attempt. Follow `accounts.next_cursor`
to the end even if one of the two collections is empty. Restart a stale view
from the first page.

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
