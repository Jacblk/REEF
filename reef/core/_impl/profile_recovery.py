"""Owner-only offline inspection and confirmed repair of private bootstrap metadata."""

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat

from reef._foundation import digest
from reef.brains.contracts import valid_model_name
from reef.memories import OrdinaryMemoryProfile, SyntheticMemoryProfile
from . import context_policies
from .accounts import AccountStore, identifier
from .api_providers import API_KEY_PROVIDERS
from .ownership import ExecutionOwnership
from .profile_store import (FORMAT, LEGACY, _RECORDS, _decode_profile, _private_file,
                            _private_root, _profile_bytes, _publish_profile, _sync,
                            inspect_records, validate_connections)
from .runtime import _checked_connection, _configuration_lock, _linux_principal


_LEGACY_CONTEXT = ("context_compaction", "context_compaction_overrides")
_FIELDS = {"format", "enabled", "principal", "profile_id", "kernel", "oauth_profile",
           "image", "image_sha256", "qemu_binary", "local_desktop", "chat_enabled", "max_members",
           "memory_mb", "memory_slots", "memory_root", "vcpus", "disk_mb", "budgets",
           "synthetic_memory", "ordinary_memory", "ordinary_memory_pending", "ordinary_memory_binding",
           "default_connection", "connection_store"} | _RECORDS | set(_LEGACY_CONTEXT)


class ProfileChangeError(ValueError):
    """A fixed, non-secret operator diagnostic."""

    def __init__(self, reason, message=None):
        super().__init__(message or reason)
        self.reason = reason


def _check_identity(profile, principal):
    if profile.get("format") not in (LEGACY, FORMAT):
        raise ProfileChangeError("unsupported_profile_format")
    if profile.get("enabled") is not True or profile.get("principal") != principal:
        raise PermissionError("Core operator or profile unavailable")
    identifier(profile.get("profile_id"))


def _settings(root, profile):
    """Validate routes and custody separately from potentially damaged legacy policies."""
    if profile.keys() - _FIELDS or "model" in profile:
        raise ValueError("Unsupported Core configuration fields")
    if ("synthetic_memory" in profile and "ordinary_memory" in profile
            or "ordinary_memory_pending" in profile and
            (profile["ordinary_memory_pending"] is not True or "ordinary_memory" not in profile)):
        raise ValueError("Invalid Core memory custody")
    for key in ("synthetic_memory", "ordinary_memory"):
        if key in profile:
            entry = profile[key]
            if type(entry) is not dict or type(entry.get("version")) is not int or entry["version"] != 1:
                raise ValueError("Invalid Core memory profile")
            values = {k: v for k, v in entry.items() if k != "version"}
            if key == "ordinary_memory":
                OrdinaryMemoryProfile.from_config(values)
            else:
                SyntheticMemoryProfile(**values)
    plain = {k: v for k, v in profile.items() if k not in _LEGACY_CONTEXT}
    if profile["format"] == FORMAT:
        if "connection_store" not in profile or _RECORDS & profile.keys():
            raise ValueError("Unexpected Core bootstrap format")
        try:
            plain.update(inspect_records(root, profile))
        except (OSError, sqlite3.Error, TypeError, ValueError, KeyError) as error:
            raise ProfileChangeError("connection_store_unavailable") from error
    else:
        if "connection_store" in profile:
            raise ValueError("Unexpected Core connection store")
        context_policies.upgrade_legacy(plain)
    validate_connections(plain)
    for name, row in plain.get("connections", {}).items():
        try:
            _checked_connection(name, row, API_KEY_PROVIDERS, admin="owner_human_id" not in row)
        except PermissionError as error:
            raise ProfileChangeError("unavailable_connection") from error
    return plain


def _damaged_policy(profile):
    policy = profile.get("context_compaction")
    windows = profile.get("context_compaction_overrides")
    if (type(policy) is dict and "version" in policy and policy["version"] not in (2, 3)
            or type(windows) is dict and "version" in windows and windows["version"] != 3
            and (type(windows.get("connections")) is dict or not any(
                row["model"] == "version" for row in profile.get("connections", {}).values()))):
        raise ProfileChangeError("unsupported_compaction_version")
    if profile["format"] == FORMAT:
        return any(key in profile for key in _LEGACY_CONTEXT)
    try:
        upgraded = context_policies.upgrade_legacy(deepcopy(profile))
        context_policies.validate(upgraded)
        return bool(context_policies.unresolved(upgraded))
    except (TypeError, ValueError, KeyError, RecursionError):
        return True


class OfflineProfile:
    """Read private profile metadata without constructing a Core or opening credentials."""

    def __init__(self, root):
        self.root = _private_root(root)
        self.principal = _linux_principal()

    def _current(self):
        # Receipt inspection needs current operator authority, not a usable runtime.
        profile = _decode_profile(_profile_bytes(self.root))
        _check_identity(profile, self.principal)
        folder = self.root / "recovery"
        if os.path.lexists(folder):
            _private_root(folder)
        return profile

    def diagnose(self):
        try:
            raw = _profile_bytes(self.root)
        except FileNotFoundError:
            return {"state": "missing_profile"}
        except ValueError:
            return {"state": "oversized_profile"}
        try:
            profile = _decode_profile(raw)
        except ValueError:
            return {"state": "invalid_json"}
        if profile.get("format") not in (LEGACY, FORMAT):
            return {"state": "unsupported_format"}
        _check_identity(profile, self.principal)
        try:
            action, _, changes = self._forward(raw)
        except ProfileChangeError as error:
            return {"state": error.reason}
        except (TypeError, ValueError, PermissionError):
            return {"state": "invalid_profile"}
        state = {None: "valid", "profile-migrate": "legacy_model", "profile-repair": "invalid_compaction"}
        key = "image" if "image" in profile else "kernel"
        return {"state": state[action], "action": action,
                key: _asset_status(profile[key]) if key in profile else "not_configured",
                "clear_compaction": "remove" in changes}

    def _forward(self, original):
        """Derive the only supported transition from this exact source document."""
        profile = _decode_profile(original)
        _check_identity(profile, self.principal)
        changes = {}
        action = None
        if "model" in profile:
            model = profile.pop("model")
            rows = profile.get("connections", {})
            if (profile["format"] != LEGACY or not valid_model_name(model)
                    or type(rows) is not dict or "reef-core" in rows):
                raise ValueError("Invalid or conflicting legacy connection")
            # 4c0148b used this exact ID, auth path and model. An explicit effort
            # would change the fingerprint of already bound brain generations.
            row = {"provider": "OpenAI", "auth_method": "oauth", "model": model}
            profile["connections"] = {**rows, "reef-core": {**row, "endpoint": "", "legacy_builtin": True}}
            profile.setdefault("default_connection", "reef-core")
            changes = {"connection": {"connection_id": "reef-core", **row},
                       "default_connection": profile["default_connection"],
                       "account_binding": "explicit_binding_required"}
            action = "profile-migrate"
        settings = _settings(self.root, profile)
        if _damaged_policy(profile):
            removed = [key for key in _LEGACY_CONTEXT if key in profile]
            if not removed:
                raise ValueError("Unsupported context damage")
            for key in removed:
                del profile[key]
            changes["remove"] = removed
            action = action or "profile-repair"
        if not action:
            return None, original, changes
        # Preserve connection registration order when the old model is added.
        candidate = (json.dumps(profile, ensure_ascii=True, allow_nan=False, separators=(",", ":")) + "\n").encode("ascii")
        if _decode_profile(candidate) != profile or _damaged_policy(profile):
            raise ValueError("Candidate did not round trip")
        if profile["format"] == FORMAT:
            changes["connection_state"] = digest(settings)
        return action, candidate, changes

    def _check_legacy_accounts(self):
        # The old all-zero account used the host OAuth directory. An explicit
        # binding to it cannot be reinterpreted as a per-account directory.
        store = AccountStore(self.root)
        if os.path.lexists(store.path):
            _private_file(store.path.lstat())
        for binding in store.read()["bindings"].values():
            if binding["account_id"] == "0" * 32 or binding["state"] == "pending":
                raise ProfileChangeError("legacy_account_binding_requires_review")

    def _plan(self, action, backup):
        if action not in {"profile-migrate", "profile-repair", "profile-rollback"}:
            raise ValueError("Unknown profile operation")
        original = _profile_bytes(self.root)
        _check_identity(_decode_profile(original), self.principal)
        if action == "profile-rollback":
            if type(backup) is not str or not re.fullmatch(r"core\.json\.[0-9a-f]{64}\.bak", backup):
                raise ValueError("Invalid backup name")
            target = _profile_bytes(self.root, backup)
            transition, converted, prior = self._forward(target)
            if not transition or backup != _backup_name(target, prior) or converted != original:
                raise PermissionError("Backup does not produce this exact configuration")
            changes = {"undo": transition, "restores_prior_configuration": True}
            if "connection_state" in prior:
                changes["connection_state"] = prior["connection_state"]
        else:
            transition, target, changes = self._forward(original)
            if transition is None and action == "profile-migrate":
                return {"state": "not_required"}, original, original
            if transition != action:
                raise ProfileChangeError("profile_change_not_applicable")
            if action == "profile-migrate":
                self._check_legacy_accounts()
            backup = _backup_name(original, changes)
        info = self.root.stat()
        token = digest([action, str(self.root), info.st_dev, info.st_ino, backup, changes,
                        hashlib.sha256(original).hexdigest(), hashlib.sha256(target).hexdigest()])
        return {"state": "preview", "action": action, "confirmation": token,
                "backup": backup, **changes}, original, target

    def change(self, action, *, apply, confirm, backup=None, clear_compaction=False):
        plan, original, target = self._plan(action, backup)
        if not apply and confirm is None:
            return plan
        if not apply or not confirm or confirm != plan.get("confirmation"):
            raise ProfileChangeError("profile_confirmation_required")
        if clear_compaction != ("remove" in plan):
            raise ProfileChangeError("profile_clear_compaction_confirmation_mismatch")
        with ExecutionOwnership(self.root).hold(owner=True), _configuration_lock(self.root):
            if self._plan(action, backup) != (plan, original, target):
                raise ProfileChangeError("profile_changed")
            if action != "profile-rollback":
                name = plan["backup"]
                if not os.path.lexists(self.root / name):
                    _publish_profile(self.root, original, name=name)
                if _profile_bytes(self.root, name) != original:
                    raise PermissionError("Profile backup differs")
                _sync(self.root)
            try:
                _publish_profile(self.root, target, expected=original)
                published = _profile_bytes(self.root)
                if published != target:
                    raise PermissionError("Published profile changed")
                if action != "profile-rollback":
                    if self._forward(published)[0] is not None:
                        raise ProfileChangeError("profile_publication_unconfirmed")
            except BaseException:
                # Even a directory sync failure can occur after replacement.
                # Never roll back over someone else's subsequent publication.
                try:
                    current = _profile_bytes(self.root)
                    if current == target:
                        _publish_profile(self.root, original, expected=target)
                    if _profile_bytes(self.root) != original:
                        raise PermissionError("Concurrent profile change")
                except Exception as error:
                    raise ProfileChangeError("profile_rollback_unconfirmed") from error
                raise
        return {**plan, "state": "applied"}


def _backup_name(raw, changes):
    token = hashlib.sha256(raw).hexdigest()
    if "connection_state" in changes:
        token = digest([token, changes["connection_state"]])
    return "core.json." + token + ".bak"


def _asset_status(value):
    path = Path(value)
    try:
        info = path.lstat()
        if (path.resolve(strict=True) == path and stat.S_ISREG(info.st_mode)
                and info.st_nlink == 1 and not info.st_mode & 0o022):
            return "present"
    except FileNotFoundError:
        return "missing"
    except (OSError, RuntimeError):
        pass
    return "unsafe_or_unavailable"
