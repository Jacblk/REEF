# Core ownership and member habitats

Core owns authentication and orchestrates member execution. It composes existing
Reef identities, capability authorization and durable brain operations. Each
member receives an independent QEMU VM; allocating that VM does not create a
second principal or grant authority beyond the member's existing policy.

## Responsibility and placement

| Location | Responsibility | Data retained there |
| --- | --- | --- |
| Core host | OAuth login and refresh, model requests, agent loop, authorization, habitat allocation and recovery | Protected OAuth profile, member/brain/habitat journals and full harness context |
| Member QEMU guest | Capability validation and delegated file/process execution | Member workspace and original guest-tool operation journal |
| OpenAI | Application authentication and one requested inference step | The request context allowed by the documented stateless OAuth route |

Provider implementation remains reusable in `reef.brains`. `CoreModelAccess`
owns its OAuth, CredentialBroker and model instances in the core-managed profile;
source-code location does not grant credential ownership to a member. Its
`for_member(member_id, authorize)` proxy validates the existing MemberRegistry
identity, retention, model policy and request limits. It rechecks member
authorization and the harness guard when dispatching inference.

The proxy always selects the core-owned credential reference. A member cannot
choose another account, ask for a token lease, refresh a session or perform login.
Operator account status, login and refresh remain separate core actions. The
current direct OAuth route, namespaced tools and streaming restrictions are
unchanged from the [agent guide](reef-agent.md#authentication-and-model-access).

Credentials stay on the core host. They are excluded from guest images, guest
disks, shared directories, tool frames and guest process environments. The guest
image contains its member binding and execution runtime, not the OAuth profile,
brain store or harness journal. No host filesystem share is enabled by the QEMU
profile.

## Guest execution

Core allocates a private disk and QEMU runtime for the selected member. Memory,
vCPU and disk limits belong to the trusted allocation. The Linux execution
profile requires a non-root core account with KVM access and trusted boot assets;
there is no silent fallback to host shell execution or another runtime.

The agent loop and model connection remain in core. Model-selected tool calls
cross the member's bound serial control channel and are validated again by a
guest Session. File and process actions execute inside that VM. The dispatcher
keeps its private operation journal separate from the writable member workspace,
and member processes run under an unprivileged guest UID.

The profile has no external guest network adapter. Filesystem and process
authority inside the guest does not imply network or installation permission.
Adding such capabilities requires an explicit delegated profile; neither model
text nor a newly written script can change the core's grant.

The existing local member bootstrap, filesystem-only agent operator and Codex
app-server integration remain supported alternatives. They do not acquire QEMU
isolation merely because these modules exist.

## Original operations and recovery

Member creation, habitat allocation/start/stop, brain turns and tool calls retain
their existing operation contracts. Core records intent before external effects.
QEMU observations bind the original allocation and runtime identity; process IDs
alone are insufficient evidence. An uncertain launch remains unresolved until
the original runtime can be established or confirmed to have ended.

On the original trusted core host, observation can confirm that a recorded QEMU
process ended across a host reboot. If QMP cannot confirm the original runtime,
the driver compares its recorded host boot ID with the current kernel boot ID.
Both IDs must be canonical, nonzero UUIDs, and the original PID must be recorded.
Different IDs establish `stopped`: the original process belonged to a kernel
instance that ended. Linux exposes this ID through `/proc/sys/kernel/random/boot_id`;
it changes between boots, as described in the
[systemd boot-ID reference](https://www.freedesktop.org/software/systemd/man/latest/sd_id128_get_boot.html).

Missing launch evidence or an unreadable or malformed boot ID cannot establish
that a reboot ended the process. Such cases remain `unknown` unless other
original-runtime evidence establishes the outcome. Within the same boot, a lost
QMP connection while the original process still exists also remains `unknown`.
Observation never launches a replacement, signals a reused PID, or establishes
completion of guest or model operations. Original start receipts remain unchanged;
use `habitat --member` to observe the current execution state.

The guest channel uses bounded frames and request correlation. A lost response
does not authorize a replacement tool operation: core looks up the original
member/scope/capability/operation reference and requires terminal evidence before
continuing the harness. Failure to establish completion remains `unknown`.

Before acknowledging a process result, the guest confirms that member processes
have exited and synchronizes the state filesystem. Unconfirmed containment stops
the dispatcher instead of allowing root file operations to race surviving member
code. Workspace journals use SQLite `synchronous=EXTRA`, which also synchronizes
the directory after deleting a rollback journal; `FULL` alone does not provide
that power-loss guarantee in DELETE mode. See the
[SQLite synchronization documentation](https://www.sqlite.org/pragma.html#pragma_synchronous).

OAuth refresh remains explicit and serialized around the rotating-token exchange;
an operator can authorize the [maintenance timer](#scheduled-oauth-maintenance)
to invoke that action periodically.
Lost model responses retain the same limitations as the stateless Responses
route: absence of local completion evidence is not permission to replay inference.

## Limits and verification

The implemented isolation profile excludes host filesystem sharing and guest
networking. It still trusts the core OS account, installed QEMU/KVM and the guest
kernel. It does not establish protection from host compromise, hypervisor escape,
or every concurrent/combined failure. Reboot observation assumes the state remains
on the original trusted host. It does not support copied or migrated core stores,
host snapshot rollback, or fencing execution on another machine. Automatic VM
startup, VM memory restoration, and unattended continuous service are outside
this recovery behavior. Full power-loss durability and recovery need separate
live evidence; a boot-ID comparison establishes only that the old process ended.

The offline `core` test group includes the core and habitats suites in addition
to existing capability, member and brain tests. Repository checks reject imports
of core from lower-level modules and private imports between module owners.
See [development checks](development.md#current-commands).

Local fixtures establish only the behavior they exercise. Real KVM boot, member
tool execution, model inference and artifact correctness require separate bounded
live verification. Keep those records and machine-specific configuration under
ignored local paths; do not infer live success from fixture or catalog results.

## Operator workflow

Run these commands from the project root on the Linux core host. Set `CORE_ROOT`
to a new private directory with a short absolute path and `GUEST_KERNEL` to a trusted
readable Linux kernel with built-in virtio block, ext4 and serial support. QEMU, KVM,
BusyBox, Python and `mkfs.ext4` must already be available; the operator does not
install packages.

`init` does not require a model. Omitting `--model` writes format `reef-core-v1`
with no top-level `model` field and no built-in `reef-core` connection. Nothing
fills that omission with a placeholder slug. `login`, `status` and `refresh` still
belong to the OAuth account. `models` returns `model_not_configured` and does not
call the provider. `create` without `--connection` returns the same reason until
a default connection exists.

```sh
python -m reef.core --root "$CORE_ROOT" init --kernel "$GUEST_KERNEL" --max-members 2
python -m reef.core --root "$CORE_ROOT" connections
```

Set `MODEL` only when this root should also keep the built-in ChatGPT connection
named `reef-core`. An existing root that already stores a model, including one
initialized with `gpt-6.1-sol`, keeps that field and that implicit default.
Opening it does not rewrite the profile. Do not run `init` again on that root.

```sh
python -m reef.core --root "$CORE_ROOT" init --kernel "$GUEST_KERNEL" --model "$MODEL" --max-members 2
python -m reef.core --root "$CORE_ROOT" login --port "$CALLBACK_PORT"
python -m reef.core --root "$CORE_ROOT" status
python -m reef.core --root "$CORE_ROOT" models
```

The login listener runs on the core host's loopback interface. For a remote core,
forward `CALLBACK_PORT` from the operator computer to the same loopback port on
the core over SSH before opening the printed link. `CORE_SSH_HOST` identifies the
configured SSH host and `CORE_CALLBACK_HOST` is its loopback address:

```sh
ssh -N -L "${CALLBACK_PORT}:${CORE_CALLBACK_HOST}:${CALLBACK_PORT}" "$CORE_SSH_HOST"
```

Login and refresh belong to the core profile. Do not copy another application's
credentials or a platform-protected profile from another machine. Use `refresh`
when renewal is needed, manually or through an installed maintenance timer.
A model catalog is not an inference test.
When rebuilding a core configuration on the same host, `init --oauth-profile`
can reference an existing private Reef-owned OAuth directory without copying its
credentials. That directory must remain outside guest images and shared paths.

Choose and retain a distinct 32-character lowercase hexadecimal operation ID for
each mutation below. Read `MEMBER_ID` from the original create result. Commands
never allocate a replacement operation ID to resolve an uncertain result. The
create below uses the configured default connection. A root initialized without
`--model` rejects that create with `model_not_configured` until
`set-default-connection` names a registered connection.

```sh
python -m reef.core --root "$CORE_ROOT" create --name "Analysis member" --operation-id "$CREATE_OP"
python -m reef.core --root "$CORE_ROOT" allocate --member "$MEMBER_ID" --operation-id "$ALLOCATE_OP"
python -m reef.core --root "$CORE_ROOT" start --member "$MEMBER_ID" --operation-id "$START_OP"
python -m reef.core --root "$CORE_ROOT" habitat --member "$MEMBER_ID"
python -m reef.core --root "$CORE_ROOT" run --member "$MEMBER_ID" --operation-id "$TURN_OP" --objective "$OBJECTIVE"
python -m reef.core --root "$CORE_ROOT" read --member "$MEMBER_ID"
python -m reef.core --root "$CORE_ROOT" events --member "$MEMBER_ID"
python -m reef.core --root "$CORE_ROOT" stop --member "$MEMBER_ID" --operation-id "$STOP_OP"
```

Repeat create/allocate/start for a second member to obtain another disk, QEMU
process and guest boot. A member sees `tools.discover`/`tools.connect` and its own
workspace capability. It cannot discover the operator's habitat or OAuth actions.
Guest `workspace.run` accepts an argument vector, including scripts the member
writes; Python is available in the image. The guest has no package repository
or external network access in this profile.

The defaults are 512 MiB RAM, one vCPU and a 128 MiB persistent disk per member.
New Core-managed turns explicitly have no total elapsed-time or model-step
ceiling. Individual model requests retain their configured timeout (90 seconds
by default), while tool safeguards, context capacity and a 128 MiB turn-evidence
admission budget remain finite. Existing durable turns retain their saved
policies and elapsed origin. These are local safeguards; the route does not
promise server-enforced completion-token limits. Subscription activity also
requires the [account and resource admission gates](activity-admission.md). The
default OpenAI OAuth connection, present when `init` was given `--model`, does not
set `reasoning.effort`; its provider default reasoning strength is not reported
as a verified value. Named OAuth
profiles can explicitly select model and reasoning effort as described below.

`lookup --capability habitats --operation-id "$START_OP"` observes the original
launch. Brain `resume` and `interrupt` accept a member and a new control operation
ID while retaining the original turn's identity. They do not replay an uncertain
model response or guest mutation. A finite caller wait does not interrupt active
work before returning its settled durable observation. Stopping QEMU preserves
the member disk and journals; starting it again requires an explicit new start
operation and produces a new guest boot identity. The same applies after a host
reboot is observed as `stopped`: a new authorized `start` reuses the original
persistent disk and still checks member eligibility, including retention. It
does not replay an unfinished guest or model operation or restore VM memory.

## Scheduled OAuth maintenance

An operator-installed systemd user timer can maintain the existing core-owned
ChatGPT OAuth registration. Each invocation uses the ordinary `refresh` action
with a five-minute advance window:

```sh
python -B -m reef.core --root "$CORE_ROOT" refresh --refresh-window-seconds 300
```

The advance window is bounded to 0 through 300 seconds; omitting the option keeps
the existing 30-second default. A credential outside the selected window causes
no token exchange. The timer checks every minute so renewal can begin before
expiry. This is scheduled authority to refresh, not implicit renewal by reads:
`status`, member `read`, and `events` retain their existing read behavior. The
maintenance action neither starts a VM nor runs or resumes a member task.
OpenAI's [refresh guidance](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions#refreshing-tokens)
calls for renewal near expiry and serialized exchanges for a rotating session.
The 300-second advance window is Reef's maintenance configuration.

The [service example](../tools/reef-oauth-refresh.service.example) uses
`Type=oneshot`, a 120-second start timeout, a private umask, and no immediate
restart policy. The [timer example](../tools/reef-oauth-refresh.timer.example)
combines a calendar check every minute with `OnStartupSec=30s`,
`Persistent=true`, and `AccuracySec=1s`. A missed calendar check is caught up once
when the timer becomes active again. The startup trigger also runs after the
user manager starts; enabling it after the startup deadline triggers it
immediately. These settings do not promise that network connectivity is ready.
See the [systemd timer reference](https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html).

Install as the same non-root OS account that owns the existing core profile.
Run the following copy commands from the project root:

```sh
install -d -m 700 "$HOME/.config/systemd/user"
install -m 600 tools/reef-oauth-refresh.service.example "$HOME/.config/systemd/user/reef-oauth-refresh.service"
install -m 600 tools/reef-oauth-refresh.timer.example "$HOME/.config/systemd/user/reef-oauth-refresh.timer"
```

Before enabling the timer, edit the installed service's `WorkingDirectory` and
`ExecStart` to use the existing source checkout, Python executable, and private
`CORE_ROOT`. The example's `%h/.local/share/reef/source` and
`%h/.local/share/reef/core` are deployment placeholders, not instructions to move
or copy credential files. The selected core profile continues to own its
configured OAuth registration.

User lingering must be enabled if maintenance should start at boot without an
interactive login and continue after logout. Check it first, and run
`loginctl enable-linger "$USER"` if needed and authorized by the host's policy.
This behavior is documented by
[loginctl](https://www.freedesktop.org/software/systemd/man/latest/loginctl.html).
Then verify the installed units and enable the timer:

```sh
loginctl show-user "$USER" -p Linger
systemd-analyze --user verify "$HOME/.config/systemd/user/reef-oauth-refresh.service" "$HOME/.config/systemd/user/reef-oauth-refresh.timer"
systemctl --user daemon-reload
systemctl --user enable --now reef-oauth-refresh.timer
systemctl --user list-timers --all reef-oauth-refresh.timer
systemctl --user status reef-oauth-refresh.service reef-oauth-refresh.timer
journalctl --user -u reef-oauth-refresh.service -n 20 --no-pager
```

Credential readers wait up to 120 seconds for an active maintenance exchange to
settle before inspecting the saved state. This wait does not initiate refresh;
exceeding it leaves credential access unavailable. A pending marker left by an interrupted
exchange remains `unknown` after the lock is released.

Refresh still uses the profile lock and the durable pending marker around the
rotating-token exchange. If login holds the lock, this invocation reports
`oauth_profile_busy` without exchanging tokens; the next scheduled check tries
again. A lost or interrupted exchange remains `unknown` with its pending marker.
Later timer invocations do not resend that uncertain exchange. A confirmed
invalid grant, revoked token, or missing credential reports `auth_required` and
requires operator sign-in. These outcomes remain visible in the service journal;
the timer neither clears pending state nor starts an interactive login.

To stop future scheduled checks:

```sh
systemctl --user disable --now reef-oauth-refresh.timer
```

Disabling the timer does not interrupt an already-running refresh. Allow that
bounded invocation to settle before maintenance of the credential profile.

## Add an API-key member

API-key providers share one registration path. Each vendor is a row in
[`reef/core/_impl/api_providers.py`](../reef/core/_impl/api_providers.py):
provider name, official HTTPS endpoint, default model id, and either a fixed
list of model ids or free-form ids of 1 to 200 characters from ASCII letters,
digits, and `._:-`. Authentication on every row is `api_credentials`. The
saved endpoint is the row's endpoint. A caller cannot supply a different URL.
OpenAI OAuth is a separate auth method and is not a row in this table.

DeepSeek is the built-in row. Its endpoint stays
`https://api.deepseek.com/responses` and its default model stays
`deepseek-flash`. `register-deepseek` is that row's convenience command. Omit
`--model` to keep `deepseek-flash`. Omit `--reasoning-effort` to keep `max`.
`register-api-key --provider DeepSeek` stores the same connection.
Reef stores the chosen model id and sends it unchanged. It does not replace
another id with `deepseek-flash`. Registration does not call a provider and
does not require a key. A malformed id, or an id outside a row's list, is
rejected with `invalid_api_model` before the profile changes. An unknown
provider name is rejected with `unknown_api_provider`. A saved connection that
does not match its row stays unavailable; loading it does not rewrite the profile.

An existing root that already records `deepseek-flash` on that official route
loads as before, including when no API key is installed. You do not need to
register it again or edit the root. A second DeepSeek model needs its own
`--connection` name. Repeating a name with the same model and effort leaves
that connection in place; a different model or effort is rejected.
`set-api-key` and `key-status` still default `--connection` to `deepseek-flash`,
so pass the other connection name when its key is separate. The API key remains
in the core profile, outside every guest image and workspace. See the
[DeepSeek Responses reference](https://api-docs.deepseek.com/api/create-response/).

To add another API-key vendor later, add one `ApiKeyProvider` row. Do not add
a new `register_*` function. Then use the shared command, for example
`register-api-key --provider Example --connection example-small`. DeepSeek's
row names the existing Responses request adapter. A new row can be registered
and loaded before its own adapter exists. Model access then refuses that
provider, rather than sending the call through DeepSeek. When that vendor's
protocol is implemented, map the provider name to its adapter in the same
module.

Run from the project root on the core host, using a fresh original operation ID
for each mutation. `MEMBER_LIMIT` is the desired total capacity, including existing
members. Expansion preserves the registry identity, allocation pins and existing
brain operations. Configuration changes revoke stale core facades, so perform
operator configuration changes between active turns.

```sh
python -m reef.core --root "$CORE_ROOT" expand-capacity --max-members "$MEMBER_LIMIT" --operation-id "$CAPACITY_OP"
python -m reef.core --root "$CORE_ROOT" register-deepseek --connection deepseek-flash --reasoning-effort max
python -m reef.core --root "$CORE_ROOT" register-api-key --provider DeepSeek --connection deepseek-reasoner --model deepseek-reasoner --reasoning-effort high
python -m reef.core --root "$CORE_ROOT" create --name "DeepSeek Flash" --connection deepseek-flash --operation-id "$CREATE_OP"
python -m reef.core --root "$CORE_ROOT" allocate --member "$MEMBER_ID" --operation-id "$ALLOCATE_OP"
python -m reef.core --root "$CORE_ROOT" start --member "$MEMBER_ID" --operation-id "$START_OP"
python -m reef.core --root "$CORE_ROOT" set-api-key --connection deepseek-flash
python -m reef.core --root "$CORE_ROOT" key-status --connection deepseek-flash
python -m reef.core --root "$CORE_ROOT" connections
```

The `register-deepseek` command is the existing DeepSeek path. The
`register-api-key` line is the same path with an explicit provider and model.
It adds a second connection and does not change the first.
`set-api-key` requires an interactive terminal and hides input. If disabling
terminal echo fails, it refuses input rather than falling back to visible entry. It never accepts
the key as a command-line argument. A trusted pipe may use `--stdin`; do not place
a literal key in shell history, chat, source files or logs. On Linux the private
store uses owner-only directories and files; Windows storage also uses user-scoped
DPAPI. Empty input is rejected and cannot erase a working key. `key-status` proves
only that a protected, syntactically usable key exists; it does not establish
account access or sufficient balance.

Registering DeepSeek does not make it the default. To use it when `create` omits
`--connection`, run `set-default-connection --connection deepseek-flash` and confirm
the choice with `connections`. Passing `--connection deepseek-flash` on one create
leaves the saved default unchanged. `--clear` removes only that explicit choice.
When `init` stored a built-in model, clearing restores `reef-core` for later
creates. Existing member bindings stay as they were.

The new member can be created and its QEMU started before filling the key. Missing
credentials stop model inference with `auth_required`; they do not block reads or
guest tool access. Service run/resume, allocation, and autonomous activity admit
that member when the key is ready and the host has a free worker. They do not
read the ChatGPT subscription ledger. A registered connection with no key still
loads; those paths refuse it with `auth_required` until `set-api-key`.
`bind-model` can assign a registered connection to an unbound
member, but it cannot replace an existing brain binding or initial assignment.
The separate `rotate-model` command below fences an unresolved model turn before
creating a new generation. Repeating the original create operation retains the same member.
The requested connection and argument digest are saved before member creation,
so an interruption before binding cannot change providers on retry. Initial brain
binding and model assignment share the configuration lock; model and guest I/O
run outside that lock.

DeepSeek uses flat function tools and the current stateless context with plain reasoning
items. The provider adapter does not reuse OpenAI's OAuth-specific request fields
or forward credentials to another endpoint. Its default server-side output limit
is 8,192 tokens per request, including thinking; `max` controls thinking effort,
not an unlimited token budget. Reef still enforces its per-turn budgets and
requires a completed response before executing model-selected tools. Unknown
responses and tool effects are not automatically repeated.

## Configure context compaction

Compaction runs in the core-owned harness for both OpenAI OAuth and DeepSeek
API-key members. Core persists a policy for each model and the source model
metadata at the top level of its profile, separately from immutable connections.
Enabling it does not
change an existing connection fingerprint, reasoning effort, member identity,
QEMU allocation or credential store. New core profiles leave it disabled.

Run from the project root on the core host, between active turns:

```sh
python -m reef.core --root "$CORE_ROOT" configure-compaction
python -m reef.core --root "$CORE_ROOT" compaction-status
```

`configure-compaction` reads model catalogs for the registered connections and
saves each model's token window and any separate provider input limit. It preserves
explicit per-model window selections while refreshing their catalog evidence;
it does not perform inference. The default trigger is 90 percent of the selected
window, and the default usable window is 95 percent. A separate maximum input size also caps
the trigger at 95 percent of that size and caps the usable window at that size.
There is no fixed byte trigger, replacement target or eight-compaction limit.

`compaction-status` reports `enabled`, saved `context_window_overrides` when
present, each enabled model's resolved context, trigger and usable limits, and
`metadata.source`. It reads only saved configuration: it does
not call a model, open credentials, refresh the catalog or resume a task. Verify
these recorded limits before a run. For example, an Astra catalog entry declaring
a 272,000-token context and 872,000-token maximum selects the 272,000-token window
when no override is present, giving a 244,800-token trigger and 258,400-token usable
limit; it does not
automatically expand to the maximum. A DeepSeek Flash entry declaring 1,048,576
context tokens is resolved independently, including any declared input limit.

To persist an explicit window for one registered model, use its catalog-supported
maximum or a smaller supported value. For example, when the Astra catalog permits
872,000 tokens:

```sh
python -m reef.core --root "$CORE_ROOT" configure-compaction --model gpt-6-astra --context-window-tokens 872000
python -m reef.core --root "$CORE_ROOT" configure-compaction
python -m reef.core --root "$CORE_ROOT" compaction-status
```

The selected model retains that window across ordinary catalog refreshes and
disable/re-enable cycles. Core stores the operator selections separately in
`context_compaction_overrides`; the choice does not replace the provider's catalog
default or rewrite immutable model connections. Overridden metadata reports
`source: "trusted_operator"`, preserves the original provider metadata in
`catalog`, and records `selected_context_window_tokens`. With the default
percentages and no tighter input or explicit compaction limit, a selected
872,000-token window gives a 784,800-token trigger and an 828,400-token usable
window. These values follow the selection, not a hardcoded model-name rule.

Setting or clearing one model's override changes only that saved selection and
preserves other saved overrides. These commands still refresh catalog metadata
and derived limits for all registered models; they do not freeze other models'
catalog-derived policies. Clear the selected model's override to return it to its
current catalog default:

```sh
python -m reef.core --root "$CORE_ROOT" configure-compaction --model gpt-6-astra --clear-context-window
```

Every refresh validates the persisted choice against current provider limits.
If a new catalog maximum is below the selected window, configuration fails without
changing the saved policies or overrides; it does not silently lower the selected
window or use a stale maximum as current authority.

`configure-compaction --disable` disables the policy for subsequent turns while
retaining the independent override map. A later plain `configure-compaction`
re-enables it after catalog validation.
`Core.configure_compaction()` is the Python equivalent of automatic catalog
configuration. Its `context_window_overrides` argument accepts a patch such as
`{"gpt-6-astra": 872000}` to set one selection, or `{"gpt-6-astra": None}` to
clear it. Omitting the argument preserves the saved map. Setting or clearing an
override enables compaction after catalog validation, including when it was
previously disabled. A trusted embedding can also pass
`policy=ContextCompactionPolicy(context_window_tokens=..., ...)` to apply an
explicit policy to the currently registered models, or `policy=None` to disable
it. The per-model CLI above persists a window selection independently of those
resolved policy snapshots.

Only new turns snapshot the policy; old turns without a snapshot keep their
original behavior, and resumed turns retain their saved settings. New turns can
compact inherited completed history without rewriting the original turn. Core
compaction-policy changes do not revoke an active turn, which keeps its snapshot;
subsequent new turns read the latest policy. Other core configuration changes
still revoke stale facades and require reconstructing the core.

New Core-managed turns snapshot trusted `execution_limits`: the model
request transport cap is 32 MiB, and the old 256 KiB context ceiling and
32,768-token cumulative usage limit do not restrict those new turns. Existing
turns without the new snapshots retain their previous behavior. New turns have
no total elapsed-time or model-step ceiling; individual request timeouts, tool
safeguards and retained evidence limits remain. Summary calls use the same
account owner and dispatch gate, and still contribute to observed usage.

Every summary uses the member's same model, provider, reasoning effort and
core-bound credentials, with no tools offered. The original context, model and
tool evidence remains in the core journal; only the next model input is reduced.
Guest data access still requires its existing tool grant. Unresolved tool effects
block compaction, and a lost summary response remains `unknown` without automatic
replay. Summaries are included in cumulative inference usage. See the
[harness compaction contract](reef-agent.md#context-compaction) for retention,
crash recovery, bounded-input failures and summary-quality limitations.

## Change model profiles and display names

An operator can register an immutable OpenAI model profile that shares the core's
existing OAuth account. Model and explicit reasoning effort belong to the new
connection fingerprint and are passed to the provider without substitution.
Existing default and DeepSeek connection fingerprints remain unchanged. Profile
registration does not prove provider admission: an account catalog can advertise
an effort that the Responses endpoint rejects. A rejected effort is never silently
changed to another value.
Literal `ultra` is not an accepted Responses reasoning effort. Codex implements
that client policy with effort normalization and proactive task delegation;
Reef's single-step transport rejects it instead of treating it as `max`. See the
[Codex effort conversion](https://github.com/openai/codex/blob/main/codex-rs/protocol/src/openai_models/reasoning_effort.rs)
and [delegation policy](https://github.com/openai/codex/blob/main/codex-rs/core/src/session/multi_agents.rs).

```sh
python -m reef.core --root "$CORE_ROOT" register-openai --connection astra-xhigh --model gpt-6-astra --reasoning-effort xhigh
python -m reef.core --root "$CORE_ROOT" rename --member "$MEMBER_ID" --name GPT-6-Astra --operation-id "$RENAME_OP"
python -m reef.core --root "$CORE_ROOT" rotate-model --member "$MEMBER_ID" --connection astra-xhigh --expected-generation "$GENERATION" --operation-id "$ROTATE_OP"
python -m reef.core --root "$CORE_ROOT" read --member "$MEMBER_ID"
python -m reef.core --root "$CORE_ROOT" lookup-brain --member "$MEMBER_ID" --operation-id "$OLD_TURN_OP"
python -m reef.core --root "$CORE_ROOT" events --member "$MEMBER_ID" --generation "$OLD_GENERATION"
```

Read the current generation before rotation and retain each original operation
ID. The command accepts a locally settled unknown model turn only when the
Reef-owned backend can lock and fence its original execution and confirm there
are no unfinished guest tool calls. It refuses active workers, pending controls
and uncertain guest effects. Rotation is not provider cancellation: the original
unknown outcome, events and lookup result remain unchanged. A retry observes the
same rotation receipt and cannot restore an older current generation.

The committed brain binding is the current model route. `connections` reports
registered profiles and explicitly labeled `initial_member_connections`; use
`read --member` for the member's current binding and explicit reasoning effort.
New work opens a new session in the new generation. It retains the same QEMU,
disk and workspace but does not import uncertain model context from the old turn.
Historical event reads and original-operation lookup remain member-scoped.

Display names are a separate metadata overlay. `rename` preserves member IDs,
initial notes, initialization digests, private state and habitat bindings. It does
not consume another member slot, boot another VM or change model configuration.

## Remove a member

Stop the member's original QEMU before permanently removing its identity:

```sh
python -m reef.core --root "$CORE_ROOT" stop --member "$MEMBER_ID" --operation-id "$STOP_OP"
python -m reef.core --root "$CORE_ROOT" remove --member "$MEMBER_ID" --operation-id "$REMOVE_OP"
```

Core serializes habitat mutations and removal through the same configuration
lock. A running or uncertain habitat, or an unresolved native bootstrap activity,
blocks removal. The removed identity cannot run models, start a habitat, access
guest tools, activate, rotate or accept a new name. Original creation and removal
replays cannot restore it. Authorized brain reads, historical events and original
operation lookup remain available without creating model or guest bindings.

This command is logical removal, not storage erasure. It retains the private disk,
initial materials, original journals and resource reservations for audit. It does
not change shared core credentials or other members. Storage reclamation requires
a separate lifecycle operation and is not implied by a successful removal.
