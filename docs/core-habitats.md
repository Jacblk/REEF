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

OAuth refresh remains explicit and serialized around the rotating-token exchange.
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
to a new private directory with a short absolute path, `GUEST_KERNEL` to a trusted
readable Linux kernel with built-in virtio block, ext4 and serial support, and
`MODEL` to an account-visible model slug. QEMU, KVM, BusyBox, Python and `mkfs.ext4`
must already be available; the operator does not install packages.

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
explicitly when renewal is needed. A model catalog is not an inference test.
When rebuilding a core configuration on the same host, `init --oauth-profile`
can reference an existing private Reef-owned OAuth directory without copying its
credentials. That directory must remain outside guest images and shared paths.

Choose and retain a distinct 32-character lowercase hexadecimal operation ID for
each mutation below. Read `MEMBER_ID` from the original create result. Commands
never allocate a replacement operation ID to resolve an uncertain result.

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
Without token-window compaction, the default turn budgets are 16 model steps,
32 tool calls, 90 seconds per model request, 600 seconds total elapsed time and
32,768 locally observed tokens. The compaction configuration below replaces the
legacy cumulative-token and context-byte caps for new turns while retaining the
other task limits. These are local limits; the route does not promise
server-enforced completion-token limits. The
default OpenAI OAuth connection does not set `reasoning.effort`; its provider
default reasoning strength is not reported as a verified value. Named OAuth
profiles can explicitly select model and reasoning effort as described below.

`lookup --capability habitats --operation-id "$START_OP"` observes the original
launch. Brain `resume` and `interrupt` accept a member and a new control operation
ID while retaining the original turn's identity. They do not replay an uncertain
model response or guest mutation. A bounded operator wait interrupts active
work before returning its settled durable observation. Stopping QEMU preserves
the member disk and journals; starting it again requires an explicit new start
operation and produces a new guest boot identity. The same applies after a host
reboot is observed as `stopped`: a new authorized `start` reuses the original
persistent disk and still checks member eligibility, including retention. It
does not replay an unfinished guest or model operation or restore VM memory.

## Add an API-key member

Core can assign a new member to the official DeepSeek Responses route while
existing members keep their OpenAI OAuth connection. The supported model ID is
`deepseek-flash`; the new connection explicitly requests `reasoning.effort=max`.
The API key remains in the core profile, outside every guest image and workspace.
See the [DeepSeek Responses reference](https://api-docs.deepseek.com/api/create-response/).

Run from the project root on the core host, using a fresh original operation ID
for each mutation. `MEMBER_LIMIT` is the desired total capacity, including existing
members. Expansion preserves the registry identity, allocation pins and existing
brain operations. Configuration changes revoke stale core facades, so perform
operator configuration changes between active turns.

```sh
python -m reef.core --root "$CORE_ROOT" expand-capacity --max-members "$MEMBER_LIMIT" --operation-id "$CAPACITY_OP"
python -m reef.core --root "$CORE_ROOT" register-deepseek --connection deepseek-flash --reasoning-effort max
python -m reef.core --root "$CORE_ROOT" create --name "DeepSeek Flash" --connection deepseek-flash --operation-id "$CREATE_OP"
python -m reef.core --root "$CORE_ROOT" allocate --member "$MEMBER_ID" --operation-id "$ALLOCATE_OP"
python -m reef.core --root "$CORE_ROOT" start --member "$MEMBER_ID" --operation-id "$START_OP"
python -m reef.core --root "$CORE_ROOT" set-api-key --connection deepseek-flash
python -m reef.core --root "$CORE_ROOT" key-status --connection deepseek-flash
python -m reef.core --root "$CORE_ROOT" connections
```

`set-api-key` requires an interactive terminal and hides input. If disabling
terminal echo fails, it refuses input rather than falling back to visible entry. It never accepts
the key as a command-line argument. A trusted pipe may use `--stdin`; do not place
a literal key in shell history, chat, source files or logs. On Linux the private
store uses owner-only directories and files; Windows storage also uses user-scoped
DPAPI. Empty input is rejected and cannot erase a working key. `key-status` proves
only that a protected, syntactically usable key exists; it does not establish
account access or sufficient balance.

The new member can be created and its QEMU started before filling the key. Missing
credentials stop model inference with `auth_required`; they do not block reads or
guest tool access. `bind-model` can assign a registered connection to an unbound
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

New core turns with this policy snapshot trusted `execution_limits`: the model
request transport cap is 32 MiB, and the old 256 KiB context ceiling and
32,768-token cumulative usage limit do not restrict those new turns. Existing
turns without the new snapshots retain their previous behavior. Independent task
limits remain, including the core defaults of 16 model steps, 32 tool calls,
600 seconds per turn and 90 seconds per model request. Summary calls count toward
the model-step and time budgets; context compaction does not make a task unlimited.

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
