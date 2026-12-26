"""Linux operator for core-owned model credentials, connections, and member-assigned QEMU habitats."""

import argparse
import os
from pathlib import Path

from reef import build_identity


_PORT_CHANGES = ("migrate-ports", "release-ports")
_DEPLOYMENT_CHANGES = ("migrate-deployment", "rollback-deployment")
_DISK_ACTIONS = {
    "snapshot": "Stop a running QEMU and replace its saved boot disk with the current boot disk.",
    "restore": "Stop a running QEMU and discard boot disk changes by restoring its saved boot disk.",
}


def _habitat_options(command, *, birth=False, configure=False):
    command.add_argument("--memory-mb", type=int, help="Guest RAM in MiB")
    command.add_argument("--vcpus", type=int, help="Number of virtual CPUs")
    if birth:
        command.add_argument("--disk-mb", type=int, help="First disk size in MiB, set only at allocation")
    if configure:
        command.add_argument("--append-disk-mb", type=int, help="Attach a new persistent data disk in MiB")
        nested = command.add_mutually_exclusive_group()
        nested.add_argument("--nested-virtualization", dest="nested_virtualization", action="store_true",
                            default=None, help="Admin-only offline opt-in to expose host VMX/SVM to this guest")
        nested.add_argument("--no-nested-virtualization", dest="nested_virtualization", action="store_false",
                            help="Disable nested virtualization on this offline guest (default)")


def _stop_options(command):
    stop_mode = command.add_mutually_exclusive_group()
    stop_mode.add_argument("--force", dest="force", action="store_true", default=None,
                           help="Fall back to QMP quit if graceful shutdown times out")
    stop_mode.add_argument("--graceful-only", dest="force", action="store_false",
                           help="Refuse power-cut if graceful shutdown times out")


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    build = build_identity()
    revision = build["commit"] or "source"
    if build["modified"]:
        revision += " modified"
    result.add_argument("--version", action="version", version=f"REEF {build['version']} ({revision})")
    result.add_argument("--root", type=Path, help="Private core profile; keep the path short for UNIX sockets")
    commands = result.add_subparsers(dest="action", required=True)
    restore = commands.add_parser("recovery-stage", help="Stage a verified bundle as an inert read-only archive")
    restore.add_argument("--bundle", type=Path, required=True)
    restore.add_argument("--digest", required=True, help="Independently retained manifest SHA-256")
    restore.add_argument("--operation-id", required=True)
    commands.add_parser("recovery-view", help="Inspect restricted archive coverage without opening Core")
    commands.add_parser("profile-doctor", help="Inspect private configuration offline without starting Core")
    migrate = commands.add_parser("profile-migrate", allow_abbrev=False,
        help="Preview converting the legacy built-in model to the original reef-core OAuth connection")
    migrate.add_argument("--clear-compaction", action="store_true",
        help="Explicitly accept removal if the preview identifies an invalid legacy policy")
    repair = commands.add_parser("profile-repair", allow_abbrev=False,
        help="Preview removal of damaged context policies and overrides")
    repair.add_argument("--clear-compaction", action="store_true", required=True)
    rollback = commands.add_parser("profile-rollback", allow_abbrev=False,
        help="Preview restoring an exact pre-migration or pre-repair profile")
    rollback.add_argument("--backup", required=True, help="Private backup filename from the preview")
    for command in (migrate, repair, rollback):
        command.add_argument("--apply", action="store_true", help="Apply the confirmed preview")
        command.add_argument("--confirm", help="Exact confirmation digest returned by the preview")
    commands.add_parser("recovery-status", help="Inspect local staging and optional off-host backup coverage")
    lookup_recovery = commands.add_parser("recovery-lookup", help="Read an original export receipt")
    lookup_recovery.add_argument("--operation-id", required=True)
    export = commands.add_parser("recovery-export-metadata", help="Capture control metadata without member memory bodies")
    export.add_argument("--destination", type=Path, required=True)
    export.add_argument("--operation-id", required=True)
    serve = commands.add_parser("serve", help="Own Core execution and serve the protected local desktop interface")
    serve.add_argument("--manual-model-recovery", action="store_true",
                       help="Disable scheduled resumes and direct startup continuation. Confirm uncertain model isolation manually")
    serve.add_argument("--account-socket", type=Path, help="Local Linux account broker socket")
    serve.add_argument("--socket", type=Path, default=None,
                       help="Optional UNIX socket path (e.g. a shared group socket for multi-human SSH access)")
    serve.add_argument("--socket-mode", choices=("0600", "0660"), default="0600",
                       help="UNIX socket permission mode when --socket is set (default 0600)")
    serve.add_argument("--pressure-memory-mb", type=int, default=256,
                       help="Minimum available host memory in MiB")
    serve.add_argument("--pressure-storage-mb", type=int, default=256,
                       help="Minimum free Core volume space in MiB")
    serve.add_argument("--pressure-stop-member", action="append", default=[],
                       help="Authorize stopping this member's activity and QEMU under sustained pressure. Repeat per member.")
    serve.add_argument("--decision-endpoint", default=os.environ.get("REEF_DECISION_ENDPOINT"),
                       help="Existing local Laya endpoint (unix:///path/to/decision.sock). Omission leaves allocation and birth checks on the "
                            "deterministic fallback and does not approve member stops or pass termination re-checks")
    serve.add_argument("--managed-systemd", action="store_true",
                       help="Group failure restarts and launch guests in independent user services")
    serve.add_argument("--restrict-guest-network", action="store_true",
                       help="Block guest-initiated host and external routing on new launches. "
                            "Forwarded ports remain exposed. UDP requests may arrive without replies.")
    serve.add_argument("--subscription-evidence-dir", type=Path,
                       help="Operator-authorized private directory of verified subscription observations")
    serve.add_argument("--reminder-mailbox-config", type=Path,
                       default=os.environ.get("REEF_REMINDER_MAILBOX_CONFIG"),
                       help="Owner-private reminder mailbox JSON outside the checkout; omission keeps reminders paused")
    service = commands.add_parser("service", help="Connect to the existing Core service without taking ownership",
        epilog="snapshot reads desktop metadata. habitat_snapshot and habitat_restore stop a running QEMU "
               "and replace its saved or working boot disk respectively. Data disks are unaffected.")
    service.add_argument("--socket", type=Path, default=None,
                         help="Shared UNIX socket path for non-admin Linux users without access to --root")
    service.add_argument("command", choices=(
        "snapshot", "snapshot_page", "events", "lookup", "read", "habitat",
        "run", "resume", "interrupt", "allocate", "start", "stop", "habitat_resume",
        "habitat_snapshot", "habitat_restore",
        "habitat_configure", "habitat_suggest", "habitat_apply_suggestion",
        "habitat_capacity", "migrate_ports", "release_ports", "resume_allocation",
        "preview_deployment", "migrate_deployment", "rollback_deployment",
        "accounts", "account_register", "account_bind", "account_verify", "account_refresh",
        "account_logout", "account_status",
        "login_start", "login_status", "login_cancel", "resources", "subscription_check",
        "resource_events", "activity_stop", "model_recovery_check", "model_recovery_fence", "conversation_open",
        "conversations", "conversation_history", "conversation_send",
        "conversation_lookup", "group_create", "group_read", "group_manage",
        "invitations", "invitation_respond", "recovery_status",
        "collaboration_invite", "collaboration_inbox", "collaboration_status",
        "collaboration_decide", "collaboration_lookup", "collaboration_contact", "collaboration_publish",
        "recovery_lookup", "recovery_export_metadata",
        "birth_submit", "birth_precheck", "birth_approve", "birth_withdraw",
        "birth_reject", "birth_clock_stop", "birth_reorder", "birth_status",
        "birth_reviewer_note_read", "birth_reviewer_note_delete", "birth_record_delete",
        "lifecycle_status", "lifecycle_control",
        "termination_stage_a", "termination_stage_b", "termination_withdraw", "termination_clock_stop",
        "deletion_authorize", "deletion_schedule",
        "retained_storage_configure", "retained_storage_release", "resource_admissions_restore",
        "governance_change",
        "private_state_inspect", "state_loss_disclosures", "state_loss_continue",
        "human_provision", "human_reset_password", "human_remove_preview",
        "humans", "human_add", "human_remove", "human_suspend", "human_resume", "human_leave_request", "human_leave_confirm",
        "human_departure_status"))
    service.add_argument("--member", dest="member_id")
    service.add_argument("--exhaustive", action="store_true", default=None,
                         help="Probe every candidate port block for habitat_capacity")
    service.add_argument("--human", dest="human_id", help="32-char lowercase hex human ID")
    service.add_argument("--login-name", help="New managed Linux account name")
    service.add_argument("--linux-uid", dest="linux_uid", type=int, help="Non-root Linux UID for human_add")
    _habitat_options(service, birth=True, configure=True)
    _stop_options(service)
    service.add_argument("--expected-first", type=int)
    service.add_argument("--target-first", type=int)
    service.add_argument("--destination", help="New private local recovery staging directory")
    service.add_argument("--operation-id")
    service.add_argument("--target-operation-id", help="Original activity for resume, interruption or review")
    service.add_argument("--confirmation", help="Exact model_recovery_check or human_leave_request confirmation")
    service.add_argument("--objective")
    service.add_argument("--account", dest="account_id")
    service.add_argument("--alias")
    service.add_argument("--expected-version", type=int)
    service.add_argument("--deployment-version", help="Expected current Habitat version")
    service.add_argument("--target-version")
    service.add_argument("--verified-runtime", help="SHA-256 of an independently validated runtime")
    service.add_argument("--cursor", help="Page cursor from a detail or listing, or JSON cursor for events")
    service.add_argument("--conversation", dest="conversation_id")
    service.add_argument("--body-file", type=Path, help="UTF-8 message file. Long messages use a single multipart send.")
    service.add_argument("--mention", dest="mentions", action="append", help="Stable group member ID; repeat for each structured mention")
    service.add_argument("--membership-id", help="Current membership ID from group_read; required for group messages")
    service.add_argument("--title")
    service.add_argument("--group-command", dest="group_command", choices=(
        "invite", "revoke", "remove", "promote", "demote", "transfer", "rename", "leave", "close"))
    service.add_argument("--invitation", dest="invitation_id")
    service.add_argument("--decision", choices=("accept", "decline", "revoke", "close", "reopen", "publish", "withdraw",
                                                "negotiate", "withdraw_at_deadline", "forward"))
    service.add_argument("--view", choices=("pending", "outgoing", "commitments", "history"))
    service.add_argument("--change-kind", choices=("replace", "amend", "handoff"))
    service.add_argument("--parent-id", help="Original collaboration invitation ID")
    service.add_argument("--parent-terms-hash", help="Exact hash of the previous collaboration terms")
    service.add_argument("--successor-id", help="Named recipient of the remaining work")
    service.add_argument("--terms-file", type=Path, help="Original collaboration terms as UTF-8 text")
    service.add_argument("--terms-hash")
    service.add_argument("--withdrawal-seconds", type=int)
    service.add_argument("--evidence-until-ns", type=int)
    service.add_argument("--before", type=int)
    service.add_argument("--limit", type=int)
    service.add_argument("--section", help="Authorized status collection for snapshot_page")
    service.add_argument("--item-id", help="An exact identifier in the selected status collection")
    service.add_argument("--request-id", dest="request_id", help="32-char lowercase hex birth request ID")
    service.add_argument("--stage-a-id", help="Original Stage A operation ID required to confirm, withdraw, or stop its clock")
    service.add_argument("--intent", help="Explicit intent (create_member, approve_birth, or terminate)")
    service.add_argument("--display-name", dest="display_name", help="Optional display name for birth_submit or human_add")
    service.add_argument("--initial-note", dest="initial_note", help="Optional non-binding initial note for birth_submit")
    service.add_argument("--initial-note-file", dest="initial_note_file", type=Path,
                         help="UTF-8 file containing the optional initial note for birth_submit")
    service.add_argument("--reviewer-note", dest="reviewer_note", help="Optional human-only reviewer note for birth_submit")
    service.add_argument("--reviewer-note-file", dest="reviewer_note_file", type=Path,
                         help="UTF-8 file containing the optional human-only reviewer note for birth_submit")
    service.add_argument("--reason", help="Non-private rejection reason code or lifecycle control reason")
    service.add_argument("--control-action", dest="control_action",
                         choices=("emergency_stop", "suspend", "isolate"),
                         help="Direct named-human containment action for lifecycle_control")
    service.add_argument("--scope", help="Containment or deletion scope (lowercase snake_case)")
    service.add_argument("--expires-at-ns", dest="expires_at_ns", type=int,
                         help="Future control or offer expiry as Unix nanoseconds")
    service.add_argument("--capacity-bytes", dest="capacity_bytes", type=int,
                         help="Authorized retained-storage capacity in bytes")
    service.add_argument("--alert-remaining-bytes", dest="alert_remaining_bytes", type=int,
                         help="Retained-storage alert remaining margin in bytes")
    service.add_argument("--kind", help="Retained-storage obligation kind (e.g. birth_record or sealed_member)")
    service.add_argument("--reference", help="32-char lowercase hex retained-storage obligation reference")
    service.add_argument("--released-bytes", dest="released_bytes", type=int,
                         help="Independently observed released bytes for retained_storage_release")
    service.add_argument("--measurement", help="JSON safe-headroom measurement object for resource_admissions_restore")
    service.add_argument("--measurement-file", dest="measurement_file", type=Path,
                         help="UTF-8 JSON file containing the safe-headroom measurement object")
    service.add_argument("--governance-action", dest="governance_action",
                         choices=("set_public_rule", "grant_authority", "transfer_role", "expand_authority"),
                         help="Owner-only first-version governance action for governance_change")
    service.add_argument("--value", help="JSON object value for governance_change")
    service.add_argument("--value-file", dest="value_file", type=Path,
                         help="UTF-8 JSON file containing the value object for governance_change")
    check = commands.add_parser("check-resources", help="Report pre-deployment worker capacity without changing supply")
    measured = commands.add_parser("measure-resources", help="Record worker supply from host capacity and peak demand")
    for command in (check, measured):
        command.add_argument("--peaks", type=Path, help="Trusted JSON file of peak CPU and memory requirements")
    measured.add_argument("--operation-id", required=True)
    evidence = commands.add_parser("observe-resources", help="Import verified operator route evidence from a private JSON file")
    evidence.add_argument("--account", required=True)
    evidence.add_argument("--evidence", type=Path, required=True)
    evidence.add_argument("--operation-id", required=True)
    resources = commands.add_parser("resources", help="Read resource facts without inference or authorization refresh")
    resources.add_argument("--member")
    commands.add_parser("resource-operation-id", help="Issue a fresh activity, control or allocation ID")
    history = commands.add_parser("resource-history", help="List ended activities for maintenance")
    history.add_argument("--after", help="Next cursor returned by the previous page")
    commands.add_parser("compact-resources", help="Compact settled activity details and retain terminal proofs")
    recovery = commands.add_parser("recover-ledger-capacity", help="Verify and recover a closed control ledger")
    recovery.add_argument("--store", choices=("resources", "service"), required=True)
    recovery.add_argument("--authorize", action="store_true", required=True, help="Authorize archival and reopening")
    for name in ("preview-resource-deletion", "delete-resource-history"):
        history = commands.add_parser(name, help="Inspect or confirm deletion of exact settled activity IDs")
        history.add_argument("--activity-id", action="append", required=True, help="Original ID, repeat for a set")
        if name == "delete-resource-history":
            history.add_argument("--confirm", required=True, help="Confirmation from preview-resource-deletion")
    init = commands.add_parser("init")
    init.add_argument("--image", type=Path, required=True,
                      help="Trusted bootable minimal Debian 13 amd64 raw disk matching --disk-mb")
    init.add_argument("--max-members", type=int, help="Optional live enrollment ceiling")
    init.add_argument("--memory-mb", type=int, default=1024, help="Guest RAM in MiB (default 1024)")
    init.add_argument("--vcpus", type=int, default=1)
    init.add_argument("--disk-mb", type=int, default=20480, help="Guest disk size in MiB (default 20480)")
    login = commands.add_parser("login",
        help="Configure a provider connection (API key, local loopback, or Codex CLI)")
    login.add_argument("service",
        help="Service preset id (e.g. openai, anthropic, deepseek, gemini, openrouter, ollama, custom, or codex)")
    login.add_argument("--connection", default=None,
        help="Connection id to register or reuse (defaults to the service id)")
    login.add_argument("--model", default=None, help="Explicit model id to store for this connection")
    login.add_argument("--endpoint", default=None, help="Endpoint URL (for custom compatible services)")
    login.add_argument("--protocol", choices=("openai-chat", "anthropic", "openai-responses"), default=None,
        help="Wire protocol (for custom compatible services)")
    login.add_argument("--auth-method", choices=("api_credentials", "none"), default=None,
        help="Authentication method for custom endpoints (none requires loopback)")
    login.add_argument("--allow-env", action="store_true",
        help="Opt in to reading the preset's host environment variable for this connection")
    login.add_argument("--reasoning-effort", default=None,
        help="Reasoning effort level accepted by this provider")
    login.add_argument("--stdin", action="store_true",
        help="Read the API key from a trusted pipe, never a command argument")
    login.add_argument("--account", help="Registered account ID to link to the current Codex CLI login")
    logout = commands.add_parser("logout",
        help="Remove a saved API key or disconnect a subscription registration")
    logout.add_argument("--connection", default=None, help="API-key connection whose saved key should be removed")
    logout.add_argument("--account", default=None, help="Subscription account ID to disconnect")
    commands.add_parser("status")
    models_cmd = commands.add_parser("models", help="List available models for a configured connection")
    models_cmd.add_argument("--connection", default=None, help="Registered connection id (defaults to fallback connection if configured)")
    models_cmd.add_argument("--account", help="Linked Codex account ID for a subscription catalog")
    commands.add_parser("migrate-connections", help="Verify and move legacy connection records offline")
    request_status = commands.add_parser("request-status", help="Read a connection's inference limits offline")
    request_status.add_argument("--connection", required=True)
    request = commands.add_parser("configure-request", help="Set inference limits for new turns on one connection")
    request.add_argument("--connection", required=True)
    request.add_argument("--first-response-seconds", type=float)
    request.add_argument("--idle-seconds", type=float)
    total = request.add_mutually_exclusive_group()
    total.add_argument("--total-seconds", type=float, help="Include all attempts and waits")
    total.add_argument("--no-total-timeout", action="store_true")
    request.add_argument("--max-request-bytes", type=int)
    for field, label in (("response", "response body including framing"),
                         ("event", "data per SSE event"), ("result", "normalized model result")):
        group = request.add_mutually_exclusive_group()
        group.add_argument(f"--max-{field}-bytes", type=int, help=f"Maximum bytes for {label}")
        group.add_argument(f"--clear-max-{field}-bytes", action="store_true",
                           help=f"Restore automatic sizing for {label}")
    request.add_argument("--max-retries", type=int, help="Zero disables retries. An empty attempt can still be billed")
    request.add_argument("--backoff-seconds", type=float)
    commands.add_parser("compaction-status", help="Read the context policy without model or credential access")
    commands.add_parser("refresh-compaction", help="Independently refresh all available context windows")
    compaction = commands.add_parser("configure-compaction", help="Discover model token windows for new turns")
    compaction.add_argument("--disable", action="store_true")
    compaction.add_argument("--connection", help="Only change the named connection")
    compaction.add_argument("--model", help="Registered model whose persistent window override is changed")
    window = compaction.add_mutually_exclusive_group()
    window.add_argument("--context-window-tokens", type=int, help="Persist a window override across catalog refreshes")
    window.add_argument("--clear-context-window", action="store_true", help="Return this model to its catalog window")
    window.add_argument("--manual-window-tokens", type=int, help="Set a trusted connection window without a catalog")
    provider = commands.add_parser("register-deepseek",
        help="Register the built-in DeepSeek API-key route without a key")
    provider.add_argument("--connection", default="deepseek-flash")
    provider.add_argument("--model", default=None,
        help="Model id to store and send unchanged (default: deepseek-flash)")
    provider.add_argument("--reasoning-effort", choices=("none", "low", "high", "max"), default="max")
    shared = commands.add_parser("register-api-key",
        help="Register a preset or custom compatible provider connection without a key")
    shared.add_argument("--provider", required=True)
    shared.add_argument("--connection", required=True)
    shared.add_argument("--model", default=None,
        help="Model id to store and send unchanged (required when the preset defines no suggestion)")
    shared.add_argument("--reasoning-effort", default=None,
        help="Reasoning effort the provider allows")
    shared.add_argument("--endpoint", default=None, help="Custom HTTPS or loopback endpoint URL")
    shared.add_argument("--protocol", choices=("openai-chat", "anthropic", "openai-responses"), default=None,
        help="Wire protocol for custom connections")
    shared.add_argument("--auth-method", choices=("api_credentials", "none"), default=None,
        help="Authentication method (none requires a loopback endpoint)")
    shared.add_argument("--allow-env", action="store_true",
        help="Opt in to reading the preset's host environment variable on the Core host")
    local_cmd = commands.add_parser("register-local",
        help="Register a loopback local model connection (auth_method=none, e.g. Ollama or LM Studio)")
    local_cmd.add_argument("--connection", required=True)
    local_cmd.add_argument("--model", required=True)
    local_cmd.add_argument("--provider", default="Ollama", help="Local preset (Ollama, LMStudio, or Custom)")
    local_cmd.add_argument("--endpoint", default=None, help="Loopback endpoint URL (for Custom local servers)")
    local_cmd.add_argument("--reasoning-effort", default=None)
    provider = commands.add_parser("register-openai", help="Register an immutable model profile using the Codex CLI account")
    provider.add_argument("--connection", required=True)
    provider.add_argument("--model", required=True)
    provider.add_argument("--reasoning-effort", required=True,
        choices=("none", "minimal", "low", "medium", "high", "xhigh", "max"))
    chosen = commands.add_parser("set-default-connection",
        help="Choose the optional fallback connection used when create omits --connection")
    choice = chosen.add_mutually_exclusive_group(required=True)
    choice.add_argument("--connection")
    choice.add_argument("--clear", action="store_true",
        help="Clear the explicit fallback connection")
    for action, description in (
            ("rebind-model", "Bind a fresh model generation after ordinary work has settled"),
            ("rotate-model", "Fence an unresolved model turn and bind a fresh generation")):
        binding = commands.add_parser(action, help=description)
        binding.add_argument("--member", required=True)
        binding.add_argument("--connection", required=True)
        binding.add_argument("--expected-generation", type=int, required=True)
        binding.add_argument("--operation-id", required=True)
    rename = commands.add_parser("rename", help="Update display name without replacing the member")
    rename.add_argument("--member", required=True)
    rename.add_argument("--name", required=True)
    rename.add_argument("--operation-id", required=True)
    remove = commands.add_parser("remove", help="Permanently remove a stopped member; retain audit records and storage")
    remove.add_argument("--member", required=True)
    remove.add_argument("--operation-id", required=True)
    policy = commands.add_parser("set-enrollment", help="Set or clear the live enrollment ceiling")
    ceiling = policy.add_mutually_exclusive_group(required=True)
    ceiling.add_argument("--max-members", type=int)
    ceiling.add_argument("--no-limit", action="store_true")
    policy.add_argument("--operation-id", required=True)
    expand = commands.add_parser("expand-capacity")
    expand.add_argument("--max-members", type=int, required=True)
    expand.add_argument("--operation-id", required=True)
    for action in ("set-api-key", "remove-api-key", "key-status"):
        child = commands.add_parser(action)
        child.add_argument("--connection", default="deepseek-flash")
        if action == "set-api-key":
            child.add_argument("--stdin", action="store_true", help="Read the key from a trusted pipe, never a command argument")
    bind = commands.add_parser("bind-model")
    bind.add_argument("--member", required=True)
    bind.add_argument("--connection", required=True)
    commands.add_parser("connections")
    create = commands.add_parser("create")
    create.add_argument("--name", required=True)
    create.add_argument("--note", default="Work within the assigned QEMU and delegated tools.")
    create.add_argument("--operation-id", required=True)
    create.add_argument("--connection", help="Registered connection. Omit only when a fallback connection is configured")
    capacity = commands.add_parser("habitat-capacity", help="Show enrollment, reserved port blocks and disk usage")
    capacity.add_argument("--member", help="Include the current port assignment even after permanent exit")
    capacity.add_argument("--exhaustive", action="store_true", help="Probe every candidate port block")
    for action in ("preview-deployment", "set-habitat-defaults"):
        child = commands.add_parser(action)
        child.add_argument("--image", type=Path, help="Installed birth template for new guests only")
        child.add_argument("--qemu-binary", help="Absolute path to a trusted QEMU program")
        _habitat_options(child, birth=True)
        if action == "set-habitat-defaults":
            child.add_argument("--expected-version", required=True)
            child.add_argument("--target-version", required=True)
    for action in ("allocate", "configure-habitat", "start", "stop", "resume-habitat", *_DISK_ACTIONS,
                   "run", "resume", "interrupt",
                   *_PORT_CHANGES, "resume-allocation", *_DEPLOYMENT_CHANGES,
                   "read", "events", "habitat", "lookup-brain"):
        if action in _DISK_ACTIONS:
            child = commands.add_parser(action, help=_DISK_ACTIONS[action], description=_DISK_ACTIONS[action])
        else:
            child = commands.add_parser(action)
        child.add_argument("--member", required=True)
        if action in _DEPLOYMENT_CHANGES:
            child.add_argument("--expected-version", required=True)
            child.add_argument("--target-version", required=True)
            child.add_argument("--verified-runtime", help="SHA-256 of an independently validated runtime")
        if action in _PORT_CHANGES:
            child.add_argument("--expected-first", required=True, type=int)
            if action == "migrate-ports":
                child.add_argument("--target-first", required=True, type=int)
        if action in {"allocate", "configure-habitat"}:
            _habitat_options(child, birth=action == "allocate", configure=action == "configure-habitat")
        if action == "stop":
            _stop_options(child)
        if action not in {"read", "events", "habitat"}:
            child.add_argument("--operation-id", required=True)
        if action in {"run", "resume", "interrupt"}:
            child.add_argument("--wait-seconds", type=float, default=None,
                               help="Legacy compatibility argument; never a total activity deadline")
        if action == "interrupt":
            child.add_argument("--target-operation-id", required=True)
        if action == "run":
            child.add_argument("--objective", required=True)
        if action == "events":
            child.add_argument("--cursor", type=int, default=0)
            child.add_argument("--generation", type=int, help="Read a retained historical generation")
    lookup = commands.add_parser("lookup")
    lookup.add_argument("--capability", choices=("members", "habitats"), required=True)
    lookup.add_argument("--operation-id", required=True)
    return result
