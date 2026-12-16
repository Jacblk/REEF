"""Linux operator for core-owned model credentials, connections, and member-assigned QEMU habitats."""

import argparse
from functools import partial
import getpass
import json
import os
from pathlib import Path
import re
import signal
import sys
import threading
import warnings

from reef.brains import AuthRequired, ContextCompactionPolicy, ModelStepError, RefreshUnknown
from reef.core._impl.api_providers import ApiKeyRegistrationError, find_service
from reef.core._impl.runtime import Core, ModelNotConfigured
from reef.core._impl.service import CoreService, CoreServiceClient
from reef.core import LocalDecisionAdapter, RecoveryView, ReminderMailbox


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


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--root", type=Path, help="Private core profile; keep the path short for UNIX sockets")
    commands = result.add_subparsers(dest="action", required=True)
    restore = commands.add_parser("recovery-stage", help="Stage a verified bundle as an inert read-only archive")
    restore.add_argument("--bundle", type=Path, required=True)
    restore.add_argument("--digest", required=True, help="Independently retained manifest SHA-256")
    restore.add_argument("--operation-id", required=True)
    commands.add_parser("recovery-view", help="Inspect restricted archive coverage without opening Core")
    commands.add_parser("recovery-status", help="Inspect local staging and optional off-host backup coverage")
    lookup_recovery = commands.add_parser("recovery-lookup", help="Read an original export receipt")
    lookup_recovery.add_argument("--operation-id", required=True)
    export = commands.add_parser("recovery-export-metadata", help="Capture control metadata without member memory bodies")
    export.add_argument("--destination", type=Path, required=True)
    export.add_argument("--operation-id", required=True)
    serve = commands.add_parser("serve", help="Own Core execution and serve the protected local desktop interface")
    serve.add_argument("--manual-model-recovery", action="store_true",
                       help="Require operator confirmation before isolating an uncertain model request")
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
                       help="Existing local Laya endpoint. Omission leaves allocation and birth checks on the "
                            "deterministic fallback and does not approve member stops or pass termination re-checks")
    serve.add_argument("--managed-systemd", action="store_true",
                       help="Group failure restarts and launch guests in independent user services")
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
        "run", "resume", "interrupt", "allocate", "start", "stop", "habitat_snapshot", "habitat_restore",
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
        "humans", "human_add", "human_remove", "human_leave_request", "human_leave_confirm",
        "human_departure_status"))
    service.add_argument("--member", dest="member_id")
    service.add_argument("--human", dest="human_id", help="32-char lowercase hex human ID")
    service.add_argument("--linux-uid", dest="linux_uid", type=int, help="Non-root Linux UID for human_add")
    _habitat_options(service, birth=True, configure=True)
    service.add_argument("--expected-first", type=int)
    service.add_argument("--target-first", type=int)
    service.add_argument("--destination", help="New private local recovery staging directory")
    service.add_argument("--operation-id")
    service.add_argument("--target-operation-id", help="Original activity for interruption or review")
    service.add_argument("--confirmation", help="Exact model_recovery_check or human_leave_request confirmation")
    service.add_argument("--objective")
    service.add_argument("--account", dest="account_id")
    service.add_argument("--alias")
    service.add_argument("--expected-version", type=int)
    service.add_argument("--deployment-version", help="Expected current Habitat version")
    service.add_argument("--target-version")
    service.add_argument("--verified-runtime", help="SHA-256 of an independently validated runtime")
    service.add_argument("--cursor", help="JSON event cursor from a service snapshot or event response")
    service.add_argument("--conversation", dest="conversation_id")
    service.add_argument("--body-file", type=Path, help="UTF-8 message file. Long messages use a single multipart send.")
    service.add_argument("--mention", dest="mentions", action="append", help="Stable group member ID; repeat for each structured mention")
    service.add_argument("--membership-id", help="Current membership ID from group_read; required for group messages")
    service.add_argument("--title")
    service.add_argument("--group-command", dest="group_command", choices=(
        "invite", "revoke", "remove", "promote", "demote", "transfer", "rename", "leave", "close"))
    service.add_argument("--invitation", dest="invitation_id")
    service.add_argument("--decision", choices=("accept", "decline", "revoke", "close", "reopen", "publish", "withdraw"))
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
        help="Connection id to register or update (defaults to the service id)")
    login.add_argument("--model", default=None, help="Explicit model id to store for this connection")
    login.add_argument("--endpoint", default=None, help="Endpoint URL (for custom compatible services)")
    login.add_argument("--protocol", choices=("openai-chat", "anthropic", "openai-responses"), default=None,
        help="Wire protocol (for custom compatible services)")
    login.add_argument("--auth-method", choices=("api_credentials", "none"), default=None,
        help="Authentication method for custom endpoints (none requires loopback)")
    login.add_argument("--allow-env", action="store_true",
        help="Opt in to reading the preset's host environment variable for this connection")
    login.add_argument("--reasoning-effort", default="max",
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
    request.add_argument("--max-response-bytes", type=int)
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
    shared.add_argument("--reasoning-effort", default="max",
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
    local_cmd.add_argument("--reasoning-effort", default="max")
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
    for action in ("preview-deployment", "set-habitat-defaults"):
        child = commands.add_parser(action)
        child.add_argument("--image", type=Path, help="Installed birth template for new guests only")
        child.add_argument("--qemu-binary", help="Absolute path to a trusted QEMU program")
        _habitat_options(child, birth=True)
        if action == "set-habitat-defaults":
            child.add_argument("--expected-version", required=True)
            child.add_argument("--target-version", required=True)
    for action in ("allocate", "configure-habitat", "start", "stop", *_DISK_ACTIONS, "run", "resume", "interrupt",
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


def _register_api_key(core, connection_id, provider, model, reasoning_effort, *,
                      endpoint=None, protocol=None, auth_method=None, allow_env=False):
    try:
        registered = core.register_api_key(
            connection_id, provider, model=model, reasoning_effort=reasoning_effort,
            endpoint=endpoint, protocol=protocol, auth_method=auth_method, allow_env=allow_env,
        )
    except ApiKeyRegistrationError as error:
        return {"status": "rejected", "reason": error.reason}
    return {"status": "known", "result": registered}


def _read_api_key_input(prompt, *, stdin=False):
    if stdin:
        value = sys.stdin.read(16386)
        if len(value) > 16385:
            raise ValueError("Credential input exceeds its limit")
        return value.rstrip("\r\n")
    if not sys.stdin.isatty():
        raise ValueError("An interactive terminal is required for hidden credential input")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        return getpass.getpass(prompt)


def _read_utf8_file(path, limit, label):
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(label + " exceeds its byte limit")
    return data.decode("utf-8")


def run(options):
    if options.action != "service" and options.root is None:
        raise ValueError("A --root Core profile directory is required")
    if options.action == "recovery-stage":
        return {"status": "known", "result": RecoveryView.stage(options.bundle, options.root,
            options.operation_id, expected_digest=options.digest)}
    if options.action == "recovery-view":
        return {"status": "known", "result": RecoveryView(options.root).status()}
    if options.action == "service":
        if options.root is None and getattr(options, "socket", None) is None:
            raise ValueError("Either --root or --socket is required for service commands")
        arguments = {name: getattr(options, name) for name in (
            "section", "item_id", "destination", "memory_mb", "vcpus", "disk_mb", "append_disk_mb", "expected_first", "target_first",
            "target_version", "verified_runtime",
            "member_id", "human_id", "linux_uid", "operation_id", "target_operation_id", "confirmation", "objective", "account_id", "alias", "expected_version",
            "conversation_id", "before", "limit", "mentions", "title", "invitation_id", "decision", "membership_id",
            "request_id", "stage_a_id", "intent", "display_name", "reason", "scope", "expires_at_ns",
            "terms_hash", "withdrawal_seconds", "evidence_until_ns",
            "capacity_bytes", "alert_remaining_bytes", "kind", "reference", "released_bytes")
            if getattr(options, name, None) is not None}
        if options.deployment_version is not None:
            if "expected_version" in arguments:
                raise ValueError("Conflicting version fields")
            arguments["expected_version"] = options.deployment_version
        if options.cursor is not None:
            arguments["cursor"] = options.cursor if options.command in {
                "snapshot_page", "accounts", "conversations", "invitations", "collaboration_inbox",
                "group_read", "conversation_lookup"} else json.loads(options.cursor)
        if getattr(options, "terms_file", None) is not None:
            arguments["terms"] = _read_utf8_file(options.terms_file, 8192, "Terms")
        if options.command in {"conversations", "invitations"}:
            arguments.setdefault("cursor", "")
        if getattr(options, "group_command", None) is not None:
            arguments["command"] = options.group_command
        if options.command == "conversation_history":
            arguments.setdefault("before", 0)
            arguments.setdefault("limit", 32)
        if getattr(options, "body_file", None) is not None:
            arguments["body"] = options.body_file.read_bytes().decode("utf-8")
        control_action = getattr(options, "control_action", None)
        governance_action = getattr(options, "governance_action", None)
        if control_action is not None and governance_action is not None:
            raise ValueError("Only one action option may be specified")
        if control_action is not None:
            arguments["action"] = control_action
        elif governance_action is not None:
            arguments["action"] = governance_action
        for field, file_field, limit, label in (
            ("initial_note", "initial_note_file", 16384, "Initial note"),
            ("reviewer_note", "reviewer_note_file", 16384, "Reviewer note"),
        ):
            inline = getattr(options, field, None)
            file_path = getattr(options, file_field, None)
            if inline is not None and file_path is not None:
                raise ValueError(label + " cannot be supplied both inline and from a file")
            if file_path is not None:
                arguments[field] = _read_utf8_file(file_path, limit, label)
            elif inline is not None:
                arguments[field] = inline
        for field, file_field, limit, label in (
            ("measurement", "measurement_file", 16384, "Measurement"),
            ("value", "value_file", 16384, "Governance value"),
        ):
            inline = getattr(options, field, None)
            file_path = getattr(options, file_field, None)
            if inline is not None and file_path is not None:
                raise ValueError(label + " cannot be supplied both inline and from a file")
            if file_path is not None:
                arguments[field] = json.loads(_read_utf8_file(file_path, limit, label))
            elif inline is not None:
                arguments[field] = json.loads(inline)
        socket_path = getattr(options, "socket", None)
        if options.command in {"habitat_suggest", "human_remove", "human_leave_confirm"}:
            return CoreServiceClient(options.root, socket_path=socket_path, timeout_seconds=30).request(
                options.command, **arguments)
        return CoreServiceClient(options.root, socket_path=socket_path).request(options.command, **arguments)
    if options.action == "serve":
        stop = threading.Event()
        previous = {}
        try:
            for number in (signal.SIGINT, signal.SIGTERM):
                previous[number] = signal.signal(number, lambda *_: stop.set())
            adapter = LocalDecisionAdapter(options.decision_endpoint) if options.decision_endpoint else None
            mailbox = (ReminderMailbox.from_config_file(
                options.reminder_mailbox_config, state_root=options.root)
                if options.reminder_mailbox_config else None)
            managed = None
            core_options, service_options = {}, {}
            if options.managed_systemd:
                from reef.core._impl.managed_start import ManagedStart
                from reef.habitats import QemuManager
                managed = ManagedStart(os.environ.get("RUNTIME_DIRECTORY"))
                core_options["habitat_factory"] = partial(QemuManager, managed_guests=True)
                service_options["startup_group"] = managed.group
            if options.subscription_evidence_dir is not None:
                service_options["subscription_evidence_dir"] = options.subscription_evidence_dir
            if options.manual_model_recovery:
                service_options["auto_isolate_models"] = False
            core = Core(options.root, decision_model=adapter, birth_reminder_sender=mailbox, **core_options)
            serve_kwargs = {}
            if options.socket is not None:
                serve_kwargs["socket_path"] = options.socket
                serve_kwargs["socket_mode"] = int(options.socket_mode, 8)
            with CoreService(core, reminder_reply_poller=mailbox, **service_options,
                             pressure_memory_mb=options.pressure_memory_mb,
                             pressure_storage_mb=options.pressure_storage_mb,
                             pressure_stop_members=options.pressure_stop_member) as service:
                if managed is None:
                    service.serve_forever(stop_event=stop, **serve_kwargs)
                else:
                    service.serve_forever(stop_event=stop, on_stable=managed.finish, **serve_kwargs)
            if managed is not None:
                managed.finish()
            return {"status": "known", "result": {"service_stopped": True}}
        finally:
            for number, handler in previous.items():
                signal.signal(number, handler)
    if options.action == "init":
        Core.provision(options.root, image=options.image,
            max_members=options.max_members, memory_mb=options.memory_mb, vcpus=options.vcpus,
            disk_mb=options.disk_mb)
        return {"status": "known", "result": {"initialized": True}}
    core = Core(options.root)
    if options.action == "recovery-status":
        return {"status": "known", "result": core.recovery_status()}
    if options.action == "recovery-lookup":
        return core.lookup_recovery(options.operation_id)
    if options.action == "recovery-export-metadata":
        return core.export_recovery(options.destination, options.operation_id, members=[],
                                    authorize=lambda member: False)
    if options.action == "resources":
        return {"status": "known", "result": core.resource_snapshot(options.member)}
    if options.action == "resource-operation-id":
        return {"status": "known", "result": {"operation_id": core.resource_operation_id()}}
    if options.action == "resource-history":
        return core.resource_history(options.after)
    if options.action == "compact-resources":
        return core.compact_resource_history()
    if options.action in {"preview-resource-deletion", "delete-resource-history"}:
        return core.delete_resource_history(options.activity_id, actor={"kind": "human"},
            confirmation=getattr(options, "confirm", None))
    if options.action in {"check-resources", "measure-resources"}:
        peaks = None
        if options.peaks is not None:
            peaks = json.loads(_read_utf8_file(options.peaks, 16384, "Peak demand"))
            if type(peaks) is not dict:
                raise ValueError("Peak demand must be a JSON object")
        if options.action == "check-resources":
            return core.check_resources(peaks=peaks)
        return core.measure_resources(options.operation_id, peaks=peaks)
    if options.action == "observe-resources":
        path = options.evidence.absolute()
        if path.is_symlink() or path.resolve() != path or path.stat().st_size > 16384:
            raise ValueError("Invalid route evidence file")
        observation = json.loads(path.read_text(encoding="utf-8"))
        return core.observe_resources(options.account, observation, options.operation_id)
    if options.action == "migrate-connections":
        return {"status": "known", "result": core.migrate_connections()}
    if options.action == "request-status":
        return {"status": "known", "result": core.request_policy(options.connection)}
    if options.action == "configure-request":
        fields = ("first_response_seconds", "idle_seconds", "total_seconds", "max_request_bytes",
                  "max_response_bytes", "max_retries", "backoff_seconds")
        changes = {name: getattr(options, name) for name in fields if getattr(options, name) is not None}
        if options.no_total_timeout:
            changes["total_seconds"] = None
        return {"status": "known", "result": core.configure_request(options.connection, **changes)}
    if options.action == "compaction-status":
        return {"status": "known", "result": core.compaction_status()}
    if options.action == "refresh-compaction":
        return {"status": "known", "result": core.refresh_compaction()}
    if options.action == "configure-compaction":
        manual = options.manual_window_tokens
        change_window = options.context_window_tokens is not None or options.clear_context_window or manual is not None
        if (options.disable and change_window or manual is not None and not options.connection
                or options.model and not change_window):
            raise ValueError("Select a single connection for a manual window and disable separately")
        model = options.model
        if options.connection is not None and change_window:
            registered = core.connection(options.connection)["model"]
            if model is not None and model != registered:
                raise ValueError("The model must match the selected connection")
            model = registered
        if change_window and not model:
            raise ValueError("Window changes require a model or connection")
        overrides = {model: manual if manual is not None else options.context_window_tokens} if change_window else None
        selection = {"policy": None} if options.disable else {}
        if manual is not None:
            selection["policy"] = ContextCompactionPolicy(manual)
        configured = core.configure_compaction(connection_id=options.connection,
                                               context_window_overrides=overrides, **selection)
        return {"status": "known", "result": configured}
    if options.action == "set-enrollment":
        return core.set_enrollment_limit(options.max_members, options.operation_id)
    if options.action == "expand-capacity":
        return core.expand_capacity(options.max_members, options.operation_id)
    if options.action == "register-deepseek":
        return _register_api_key(core, options.connection, "DeepSeek", options.model, options.reasoning_effort)
    if options.action == "register-api-key":
        return _register_api_key(
            core, options.connection, options.provider, options.model, options.reasoning_effort,
            endpoint=options.endpoint, protocol=options.protocol,
            auth_method=options.auth_method, allow_env=options.allow_env,
        )
    if options.action == "register-local":
        try:
            registered = core.register_local(
                options.connection, model=options.model, provider=options.provider,
                endpoint=options.endpoint, reasoning_effort=options.reasoning_effort,
            )
        except ApiKeyRegistrationError as error:
            return {"status": "rejected", "reason": error.reason}
        return {"status": "known", "result": registered}
    if options.action == "register-openai":
        return {"status": "known", "result": core.register_openai(options.connection,
            model=options.model, reasoning_effort=options.reasoning_effort)}
    if options.action == "set-default-connection":
        return {"status": "known", "result": core.set_default_connection(
            None if options.clear else options.connection, clear=bool(options.clear))}
    if options.action == "rotate-model":
        return core.rotate_model(options.member, options.connection, options.expected_generation, options.operation_id)
    if options.action == "rebind-model":
        return core.rebind_model(options.member, options.connection, options.expected_generation, options.operation_id)
    if options.action == "rename":
        return core.rename_member(options.member, options.name, options.operation_id)
    if options.action == "remove":
        return core.remove_member(options.member, options.operation_id)
    if options.action in {"set-api-key", "remove-api-key", "key-status"}:
        configured = core.connection(options.connection)
        if configured["auth_method"] != "api_credentials":
            raise ValueError("An API-key connection is required")
        access = core.model_access(options.connection)
        if options.action == "set-api-key":
            value = _read_api_key_input(f"{configured['provider']} API key (hidden): ", stdin=options.stdin)
            access.set_key(value)
        elif options.action == "remove-api-key":
            return {"status": "known", "result": {**configured, **access.remove_key()}}
        status = access.credential_status() if hasattr(access, "credential_status") else access.status()
        return {"status": "known", "result": {**configured, **status}}
    if options.action == "bind-model":
        return {"status": "known", "result": core.bind_model(options.member, options.connection)}
    if options.action == "connections":
        overview = core.connections_snapshot()
        return {"status": "known", "result": {
            "connections": overview["connections"],
            "default_connection": overview["default_connection"],
            "presets": overview["presets"],
            "initial_member_connections": core.profile.get("member_connections", {}),
            "current_binding_command": "read --member MEMBER_ID"}}
    if options.action == "login":
        service = options.service.strip().lower() if isinstance(options.service, str) else None
        if service == "codex":
            if (not options.account or options.connection or options.model or options.endpoint or options.protocol
                    or options.auth_method or options.allow_env or options.stdin):
                return {"status": "rejected", "reason": "codex_account_required"}
            return core.check_codex(options.account, link=True)
        if options.account:
            raise ValueError("An account ID is only accepted for Codex")
        connection_id = options.connection or service
        if service == "custom":
            registered = _register_api_key(
                core, connection_id, "Custom", options.model, options.reasoning_effort,
                endpoint=options.endpoint, protocol=options.protocol,
                auth_method=options.auth_method, allow_env=options.allow_env,
            )
            if registered["status"] != "known":
                return registered
            configured = registered["result"]
        else:
            row = find_service(service)
            if row is None:
                return {"status": "rejected", "reason": "unknown_api_provider"}
            try:
                configured = core.connection(connection_id)
            except (PermissionError, ModelNotConfigured):
                registered = _register_api_key(
                    core, connection_id, row.provider, options.model, options.reasoning_effort,
                    endpoint=options.endpoint, protocol=options.protocol,
                    auth_method=options.auth_method, allow_env=options.allow_env,
                )
                if registered["status"] != "known":
                    return registered
                configured = registered["result"]
        if configured["auth_method"] == "none":
            return {"status": "known", "result": {**configured, "state": "ready", "source": "none"}}
        value = _read_api_key_input(f"{configured['provider']} API key (hidden): ", stdin=options.stdin)
        access = core.model_access(connection_id)
        access.set_key(value)
        status = access.credential_status() if hasattr(access, "credential_status") else access.status()
        return {"status": "known", "result": {**configured, **status}}
    if options.action == "logout":
        if options.connection:
            return {"status": "known", "result": core.remove_api_key(options.connection)}
        if not options.account:
            return {"status": "rejected", "reason": "account_required"}
        return {"status": "known", "result": core.logout_account(options.account)}
    if options.action == "status":
        return {"status": "known", "result": core.accounts_snapshot()}
    if options.action == "models":
        connection_id = options.connection or core.default_connection()
        if connection_id is None:
            return {"status": "rejected", "reason": "model_not_configured"}
        access = core.model_access(connection_id)
        if access.endpoint == "codex-cli":
            if not options.account:
                return {"status": "rejected", "reason": "codex_account_required"}
            return core.check_codex(options.account)
        return {"status": "known", "result": access.catalog()}
    if options.action == "create":
        return core.create_member(options.name, options.note, options.operation_id, connection_id=options.connection)
    if options.action in {"preview-deployment", "set-habitat-defaults"}:
        changes = {name: getattr(options, name) for name in ("memory_mb", "vcpus", "disk_mb", "image", "qemu_binary")
                   if getattr(options, name) is not None}
        if options.action == "preview-deployment":
            return {"status": "known", "result": core.preview_deployment(**changes)}
        updated = core.set_habitat_defaults(options.expected_version, options.target_version, **changes)
        return {"status": "known", "result": updated}
    if options.action in _DEPLOYMENT_CHANGES:
        command = {"member_id": options.member, "expected_version": options.expected_version,
                   "target_version": options.target_version}
        if options.verified_runtime is not None:
            command["verified_runtime"] = options.verified_runtime
        return core.execute("habitats", options.action.replace("-", "_"), command, options.operation_id)
    if options.action == "resume-allocation":
        return core.resume_allocation(options.member, options.operation_id)
    if options.action == "habitat-capacity":
        return {"status": "known", "result": core.habitat_capacity(options.member)}
    if options.action in _PORT_CHANGES:
        command = {"member_id": options.member, "expected_first": options.expected_first}
        if options.action == "migrate-ports":
            command["target_first"] = options.target_first
        return core.execute("habitats", options.action.replace("-", "_"), command, options.operation_id)
    if options.action in {"allocate", "configure-habitat", "start", "stop", "habitat", *_DISK_ACTIONS}:
        action = {"habitat": "read", "configure-habitat": "configure"}.get(options.action, options.action)
        settings = {name: getattr(options, name) for name in ("memory_mb", "vcpus", "disk_mb", "append_disk_mb")
                    if getattr(options, name, None) is not None}
        return core.execute("habitats", action, {"member_id": options.member, **settings},
                            getattr(options, "operation_id", None))
    if options.action == "lookup":
        return core.lookup({"principal": core.context.principal, "scope": core.context.scope,
            "capability": options.capability, "version": 1, "operation_id": options.operation_id})
    return core.brain(options.member, "lookup" if options.action == "lookup-brain" else options.action,
        operation_id=getattr(options, "operation_id", None), generation=getattr(options, "generation", None),
        objective=getattr(options, "objective", None), cursor=getattr(options, "cursor", 0),
        wait_seconds=getattr(options, "wait_seconds", None),
        target_operation_id=getattr(options, "target_operation_id", None))


def main():
    options = parser().parse_args()
    try:
        result = run(options)
    except KeyboardInterrupt:
        result = {"status": "unknown", "reason": "operator_interrupted"}
    except ModelNotConfigured as error:
        result = {"status": "rejected", "reason": error.reason}
    except (AuthRequired, RefreshUnknown, ModelStepError) as error:
        reason = error.reason if isinstance(error, ModelStepError) else str(error)
        if re.fullmatch(r"[a-z0-9_]{1,100}", reason) is None:
            reason = "core_model_access_unavailable"
        result = {"status": "unknown" if isinstance(error, RefreshUnknown) or getattr(error, "uncertain", False)
                  else "rejected", "reason": reason}
    except Exception as error:
        if options.action == "serve" and options.managed_systemd:
            configuration = isinstance(error, (ValueError, KeyError, PermissionError, FileNotFoundError))
            reason = "core_configuration_or_access_unavailable" if configuration else "core_service_interrupted"
            print("<3>" + json.dumps({"status": "unavailable", "reason": reason,
                                       "automatic_restart": not configuration}), file=sys.stderr, flush=True)
            return 78 if configuration else 75
        result = {"status": "rejected", "reason": "core_configuration_or_access_unavailable"}
    print(json.dumps(result, ensure_ascii=True, sort_keys=True), flush=True)
    if options.action == "service" and options.command == "birth_reviewer_note_read":
        return 0 if result["status"] == "known" else 2
    if options.action in {"logout", "remove-api-key"}:
        return 0 if result["status"] == "known" else 2
    details = result.get("result")
    state = details.get("operation_state", details.get("state")) if isinstance(details, dict) else None
    return 0 if result["status"] == "known" and state not in {"failed", "unknown", "queued", "running", "auth_required", "held"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
