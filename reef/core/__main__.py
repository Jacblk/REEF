"""Linux operator for core-owned model credentials, connections, and member-assigned QEMU habitats."""

from functools import partial
import getpass
import json
import os
import re
import signal
import sys
import threading
import warnings

from reef.brains import AuthRequired, ContextCompactionPolicy, ModelStepError, RefreshUnknown
from reef.core._impl.api_providers import (
    ApiKeyRegistrationError, ConnectionConflict, effective_effort, find_service, protocol_for,
)
from reef.core._impl.runtime import Core, ModelNotConfigured
from reef.core._impl.profile_recovery import OfflineProfile, ProfileChangeError
from reef.core._impl.recovery import lookup_export, recovery_status
from reef.core._impl.service import CoreService, CoreServiceClient
from reef.core import LocalDecisionAdapter, RecoveryView, ReminderMailbox
from ._impl.operator import _DEPLOYMENT_CHANGES, _DISK_ACTIONS, _PORT_CHANGES, parser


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
            "section", "item_id", "destination", "memory_mb", "vcpus", "disk_mb", "append_disk_mb",
            "nested_virtualization", "force", "expected_first", "target_first", "exhaustive",
            "target_version", "verified_runtime",
            "member_id", "human_id", "linux_uid", "login_name", "operation_id", "target_operation_id", "confirmation", "objective", "account_id", "alias", "expected_version",
            "conversation_id", "before", "limit", "mentions", "title", "invitation_id", "decision", "membership_id",
            "request_id", "stage_a_id", "intent", "display_name", "reason", "scope", "expires_at_ns",
            "terms_hash", "withdrawal_seconds", "evidence_until_ns",
            "view", "change_kind", "parent_id", "parent_terms_hash", "successor_id",
            "capacity_bytes", "alert_remaining_bytes", "kind", "reference", "released_bytes")
            if getattr(options, name, None) is not None}
        if options.deployment_version is not None:
            if "expected_version" in arguments:
                raise ValueError("Conflicting version fields")
            arguments["expected_version"] = options.deployment_version
        if options.cursor is not None:
            arguments["cursor"] = options.cursor if options.command in {
                "snapshot_page", "accounts", "humans", "conversations", "invitations", "collaboration_inbox",
                "group_read", "conversation_lookup", "birth_status", "lifecycle_status",
                "private_state_inspect", "state_loss_disclosures"} else json.loads(options.cursor)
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
        if options.command in {"habitat_suggest", "birth_submit", "birth_precheck", "birth_reorder",
                               "birth_approve", "termination_stage_b", "human_remove", "human_leave_confirm", "human_provision",
                               "human_reset_password", "human_resume", "human_suspend", "connection_models"}:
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
            if options.managed_systemd or options.restrict_guest_network:
                from reef.habitats import QemuManager
                core_options["habitat_factory"] = partial(QemuManager, managed_guests=options.managed_systemd,
                                                           restrict_network=options.restrict_guest_network)
            if options.managed_systemd:
                from reef.core._impl.managed_start import ManagedStart
                managed = ManagedStart(os.environ.get("RUNTIME_DIRECTORY"))
                service_options["startup_group"] = managed.group
            if options.subscription_evidence_dir is not None:
                service_options["subscription_evidence_dir"] = options.subscription_evidence_dir
            if options.account_socket:
                from ._impl.access import AccountClient
                service_options["account_host"] = AccountClient(options.account_socket)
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
    if options.action == "profile-doctor":
        return {"status": "known", "result": OfflineProfile(options.root).diagnose()}
    if options.action in {"profile-migrate", "profile-repair", "profile-rollback"}:
        return {"status": "known", "result": OfflineProfile(options.root).change(options.action,
            apply=options.apply, confirm=options.confirm, backup=getattr(options, "backup", None),
            clear_compaction=getattr(options, "clear_compaction", False))}
    if options.action == "recovery-status":
        return {"status": "known", "result": recovery_status(OfflineProfile(options.root))}
    if options.action == "recovery-lookup":
        return lookup_export(OfflineProfile(options.root), options.operation_id)
    core = Core(options.root)
    if options.action == "recovery-export-metadata":
        return core.export_recovery(options.destination, options.operation_id, members=[],
                                    authorize=lambda member: False)
    if options.action == "resources":
        return {"status": "known", "result": core.resource_snapshot(options.member)}
    if options.action == "resource-operation-id":
        return {"status": "known", "result": {"operation_id": core.resource_operation_id()}}
    if options.action == "resource-history":
        return core.resource_history(options.after)
    if options.action == "recover-ledger-capacity":
        return core.recover_ledger_capacity(options.store, actor={"kind": "human"})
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
        policy = core.effective_policy(options.connection)
        return {"status": "known", "result": policy["request"], "policy": policy}
    if options.action == "configure-request":
        fields = ("first_response_seconds", "idle_seconds", "total_seconds", "max_request_bytes",
                  "max_response_bytes", "max_event_bytes", "max_result_bytes", "max_retries", "backoff_seconds")
        changes = {name: getattr(options, name) for name in fields if getattr(options, name) is not None}
        if options.no_total_timeout:
            changes["total_seconds"] = None
        for name in ("max_response_bytes", "max_event_bytes", "max_result_bytes"):
            if getattr(options, "clear_" + name):
                changes[name] = None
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
            "unavailable_connections": overview["unavailable_connections"],
            "default_connection": overview["default_connection"],
            "presets": overview["presets"],
            "initial_member_connections": core.profile.get("member_connections", {}),
            "current_binding_command": "read --member MEMBER_ID"}}
    if options.action == "login":
        service = options.service.strip().lower() if isinstance(options.service, str) else None
        if service == "codex":
            if (not options.account or options.connection or options.model or options.endpoint or options.protocol
                    or options.auth_method or options.allow_env or options.stdin or options.reasoning_effort is not None):
                return {"status": "rejected", "reason": "codex_account_required"}
            return core.check_codex(options.account, link=True)
        if options.account:
            raise ValueError("An account ID is only accepted for Codex")
        connection_id = service if options.connection is None else options.connection
        row = find_service(service)
        if row is None and service != "custom":
            return {"status": "rejected", "reason": "unknown_api_provider"}
        provider = row.provider if row else "Custom"
        if connection_id in core.registered_connection_ids():
            try:
                configured = core.connection(connection_id, actor_human_id=core.humans.admin_id)
            except PermissionError:
                return {"status": "rejected", "reason": "connection_unavailable",
                        "resolution": "Choose a new --connection ID."}
            saved = {**configured, "allow_env": configured.get("allow_env", False)}
            if configured["auth_method"] != "oauth":
                saved["protocol"] = protocol_for(configured)
                saved["reasoning_effort"] = effective_effort(configured, saved["protocol"])
            requested = {"provider": provider, "model": options.model, "endpoint": options.endpoint,
                         "protocol": options.protocol, "auth_method": options.auth_method,
                         "allow_env": options.allow_env or None, "reasoning_effort": options.reasoning_effort}
            if configured["auth_method"] == "oauth" or any(
                    value is not None and saved.get(key) != value for key, value in requested.items()):
                raise ConnectionConflict(configured)
        else:
            registered = _register_api_key(
                core, connection_id, provider, options.model,
                options.reasoning_effort,
                endpoint=options.endpoint, protocol=options.protocol,
                auth_method=options.auth_method, allow_env=options.allow_env,
            )
            if registered["status"] != "known":
                return registered
            configured = registered["result"]
        if configured["auth_method"] == "none":
            return {"status": "known", "result": {**configured, "state": "ready", "source": "none"}}
        access = core.model_access(connection_id)
        status = access.credential_status()
        if options.stdin or not status["ready"]:
            value = _read_api_key_input(f"{configured['provider']} API key (hidden): ", stdin=options.stdin)
            core.set_api_key(connection_id, value)
            status = access.credential_status()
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
        connection_id = core.default_connection() if options.connection is None else options.connection
        if connection_id is None:
            return {"status": "rejected", "reason": "model_not_configured"}
        route = core.connection(connection_id, actor_human_id=core.humans.admin_id)
        if route["auth_method"] == "oauth" and route["provider"] == "OpenAI":
            if not options.account:
                return {"status": "rejected", "reason": "codex_account_required"}
            return core.check_codex(options.account)
        if options.account:
            return {"status": "rejected", "reason": "codex_connection_required"}
        return {"status": "known", "result": core.model_catalog(connection_id)}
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
        return {"status": "known", "result": core.habitat_capacity(options.member, exhaustive=options.exhaustive)}
    if options.action in _PORT_CHANGES:
        command = {"member_id": options.member, "expected_first": options.expected_first}
        if options.action == "migrate-ports":
            command["target_first"] = options.target_first
        return core.execute("habitats", options.action.replace("-", "_"), command, options.operation_id)
    if options.action in {"allocate", "configure-habitat", "start", "stop", "resume-habitat", "habitat", *_DISK_ACTIONS}:
        action = {"habitat": "read", "configure-habitat": "configure",
                  "resume-habitat": "resume"}.get(options.action, options.action)
        settings = {name: getattr(options, name)
                    for name in ("memory_mb", "vcpus", "disk_mb", "append_disk_mb", "nested_virtualization", "force")
                    if getattr(options, name, None) is not None}
        return core.execute("habitats", action, {"member_id": options.member, **settings},
                            getattr(options, "operation_id", None))
    if options.action == "lookup":
        return core.lookup({"principal": core.context.principal, "scope": core.context.scope,
            "capability": options.capability, "version": 1, "operation_id": options.operation_id})
    return core.brain(options.member, "lookup" if options.action == "lookup-brain" else options.action,
        operation_id=getattr(options, "operation_id", None), generation=getattr(options, "generation", None),
        objective=getattr(options, "objective", None), cursor=getattr(options, "cursor", 0),
        require_habitat=options.action == "run",
        wait_seconds=getattr(options, "wait_seconds", None),
        target_operation_id=getattr(options, "target_operation_id", None))


def main():
    options = parser().parse_args()
    try:
        result = run(options)
    except KeyboardInterrupt:
        result = {"status": "unknown", "reason": "operator_interrupted"}
    except ProfileChangeError as error:
        result = {"status": "unknown" if error.reason == "profile_rollback_unconfirmed" else "rejected",
                  "reason": error.reason}
    except ConnectionConflict as error:
        result = {"status": "rejected", "reason": error.reason, "result": error.saved,
                  "resolution": "Use the saved settings or choose a new --connection ID."}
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
