# Subscription account sign-in

The [desktop](desktop-service.md) groups subscription accounts under
**Settings & System → Authorization center**. API keys and local models can
be used independently. For GitHub Copilot, see the
[optional device sign-in instructions](model-authentication.md#optional-github-copilot-adapter-on-linux).
For Grok Build and Kimi Code, see [official client setup and device sign-in](model-authentication.md#grok-build-and-kimi-code-on-linux).
For OpenAI, the official Codex CLI on the Linux Core host owns sign-in,
renewal and requests. The desktop never handles its login credentials.

## Local use

1. Install a trusted [Codex CLI](https://developers.openai.com/codex/cli/)
   on the Linux machine running Core. Use the same operating-system user as
   the service. Each Codex registration keeps its own private `CODEX_HOME`
   under that registration. Run `codex login` in that home and select ChatGPT.
   A Windows login outside a Linux VM, a laptop connected over SSH and the
   account inside the VM are separate. Core never copies credentials between
   them.
2. Restart Core after installation or changes to its environment. It checks
   `REEF_CODEX_CLI` (absolute executable path), then the Core profile's
   `adapters/codex/bin/codex`, then its `PATH`. The selected installation
   must be trusted and executable with a clean environment. If using an npm
   wrapper, make Node available next to it or on the system path. Member
   requests run `codex exec` with that registration's `CODEX_HOME`.
   Use an absolute, canonical directory owned by the Core user. Symlinks
   and paths another user can replace are rejected. Keep that directory
   private and outside every delegated workspace.
   The child has a private working directory and no inherited desktop or
   keyring session, API keys, proxy variables or browser. Confirm the CLI can
   use the login in that service context.
3. In **Authorization center**, add a **Codex CLI** account label and link
   the CLI login. The account page shows the last check time, expiration,
   a recognized plan label if present, eligible models and reasoning efforts,
   or a reason access is blocked. Recheck after changing the login or plan.
4. Add the subscription connection in **Model providers**. Under **Members
   → Change model**, choose the connection and registration together.
   Check the result for that specific model and reasoning effort before
   assigning. Unsettled work or a changed binding version also blocks
   assignment. Explicit API-key and local connections remain separate.
5. **Disconnect** disables that registration in Reef. It leaves the shared
   CLI signed in. Reconnecting requires the original user and workspace.
   Use the official CLI separately to change its login.

The client must support `codex login status`, `codex debug models` and
`codex exec --json` for a ChatGPT login. A member step is one `codex exec` in
that registration's home. If the process reports a local command or a second
model turn, Core stops it and does not treat the step as completed. See the
[earlier app-server review](subscription-provider-research.md#earlier-app-server-review)
for the checks that preceded this path. The documented install pin remains
`@openai/codex@0.179.0-alpha.3`.

### Optional profile-local CLI installation

The pinned npm release is a **prerelease**. If you
accept that version, the example below installs it in a new directory
under an existing Linux Core profile. It leaves the system-wide CLI
unchanged. Use a trusted Node.js installation and run the commands as the
Core user. Skip the install when a compatible CLI is already available.

```sh
umask 077
: "${REEF_CORE_ROOT:?Set the absolute path of the existing Core profile}"
adapter="$REEF_CORE_ROOT/adapters/codex"
npm install --global --ignore-scripts --prefix "$adapter" @openai/codex@0.179.0-alpha.3
ln -s "$(command -v node)" "$adapter/bin/node"
"$adapter/bin/codex" --version
```

This installation is the Codex binary Core will run. Sign in separately
inside each registration's `CODEX_HOME` with `"$adapter/bin/codex" login`
and select ChatGPT. Restart Core with no conflicting `REEF_CODEX_CLI`.
A successful version check only confirms the launcher works. Linking in
Reef checks account identity and model support. The CLI check
does not measure a balance or tell you whether a request will incur charges.

### Upgrade from the retired OpenAI sign-in

Reef no longer registers an OpenAI OAuth application, opens a callback
listener, forwards a browser link, renews its tokens or sends requests with
them. Stop the [old maintenance timer](core-habitats.md#codex-cli-maintenance)
if installed. An existing verified `openai:` registration remains visible for
history and reports `codex_relink_required`. Add a fresh registration, link
Codex and reassign settled members. Upgrading never converts an old grant,
erases the old private directories or revokes a remote grant. Review old
grants separately in the provider's account settings. Preserve historical
receipts and resolve any uncertain operations before changing a binding.

## Login ownership and recovery

Only Copilot, Grok Build and Kimi Code use Reef's device login commands.
The service records the original ID before starting the client. Each
registration allows one pending attempt. `login_status` returns a device
challenge only while waiting. Complete it on the provider's official page.
Closing the desktop leaves the attempt running. `login_cancel` targets a
specific attempt and cannot undo an already committed login. A stopped or
lost process never authorizes an automatic repeat. Look up the original ID
if the result is uncertain.

The desktop saves a cancellation ID with the account and original
sign-in ID before sending `login_cancel`. If the reply is lost, select
that account in the authorization center and use **Check cancellation**.
The desktop queries `lookup` with the cancellation ID and independently
checks the sign-in with `login_status`. A completed cancellation request
can report a sign-in that had already succeeded. No device challenge is
saved in the operation ledger.

Verification, refresh and disconnect use background service receipts.
For Codex, verification can link the current CLI identity. Refresh and
`subscription_check` re-evaluate the existing link. Neither can substitute
another user. The CLI handles its own sign-in renewal. Checking does not
start a member turn. The [admission rules](activity-admission.md#subscription-evidence-during-service)
explain the difference between verified identity, current access and actual
dispatch. Expired or inconclusive evidence blocks inference.

## Account identity and routing

Registrations start empty. A new member has no subscription binding.
Registration metadata lives separately from model connections, member
identity and credentials. Device clients use separate private storage per
registration. Each Codex registration has its own `CODEX_HOME`, so two
members can forward through different ChatGPT logins at the same time.
Core pins a digest of both user and workspace. Two labels for the same
identity share accounting and whole-turn ownership. Replacing the login
inside one home cannot silently switch a member to another account.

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
Normal account snapshots read local metadata without contacting the CLI or the
provider. The activity ledger uses the canonical reference for member-turn
exclusivity, while provider evidence remains separately verified.

## Protected command interface

All examples run from the project root. IDs are 32 lowercase hexadecimal
characters; assign each new mutation its own ID and retain it for lookup.

| Service action | Required arguments | Result |
| --- | --- | --- |
| `accounts` | Optional `cursor` (empty for first page) | Up to 32 registrations and 32 bindings per page, counts and `next_cursor` |
| `subscription_check` | `account_id` | Check the verified account against its [configured subscription evidence](activity-admission.md#subscription-evidence-during-service) |
| `account_register` | `alias`, `operation_id`, optional `provider` | Registers OpenAI by default or an enabled `GitHub-Copilot`, `Grok` or `Kimi-Code` account. Exact repeats return the original result |
| `account_verify` | `account_id`, `operation_id` | Background receipt for checking a saved identity |
| `account_refresh` | `account_id`, `operation_id` | Background receipt for a client-managed session check |
| `account_status` | `account_id` | Local credential or link status |
| `account_logout` | `account_id`, `operation_id` | Disconnect the Codex registration or sign out the device client |
| `account_bind` | `member_id`, `account_id`, `expected_version`, `operation_id` | Durable binding result or explicit refusal/uncertainty |
| `connection_assign` | `member_id`, `connection_id`, `expected_generation`, `expected_version`, `operation_id`, subscription `account_id` | Assign a connection and its account together. Continue an interrupted change only with the same parameters and original ID |
| `login_start` | `account_id`, `operation_id`, `allow_plaintext=true` (device clients only) | The original login attempt |
| `login_status` | `operation_id` | Attempt state and, while waiting, its in-memory device challenge |
| `login_cancel` | `operation_id`, `target_operation_id` | The target attempt and the original cancellation ID |
| `lookup` | `operation_id` | Safe service receipt, without a device code or credentials |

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
reply is not permission to repeat a sign-in or credential
change. A confirmed durable local intent can finish under its original ID.

The [status pages](desktop-service.md#status-pages-and-original-identifiers)
keep each reply within 128 KiB. They prioritize pending attempts, distinguish
totals from recent windows and omit credentials and login challenges. Use
`login_status` for the original pending attempt. Follow `accounts.next_cursor`
to the end even if one of the two collections is empty. Restart a stale view
from the first page.

## Verification boundary

Offline tests exercise the desktop, protected commands and member transport
with synthetic issuers and clients. They cover identity changes, cancellation,
resource expiry, model restrictions, credential isolation and lost replies.
They cannot verify a real subscription or provider billing behavior. The
[Linux acceptance guide](linux-acceptance.md) separates local checks from any
separately authorized live request.
