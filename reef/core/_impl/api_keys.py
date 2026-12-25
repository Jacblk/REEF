"""Core-only API credentials with atomic protected persistence and member policy.

Linux stores an owner-private record; Windows additionally uses user-scoped
DPAPI because chmod is not an ACL. No credential file is opened at construction
or member binding, and nothing in this module is packaged into a guest image.
"""

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time
from uuid import uuid4

from reef._foundation import trusted_ancestors
from reef.brains import AuthRequired, CredentialBroker, DeepSeekResponsesModel
from reef.brains.contracts import MODEL_REQUEST_MAX_BYTES, MODEL_RESPONSE_MAX_BYTES, ModelStepError
from .model_access import _MemberModelPolicy


_CREDENTIAL = "reef-core-api-key"
_LEGACY_DEEPSEEK_CREDENTIAL = "reef-core-deepseek-api-key"
_VALID_EFFORTS = frozenset({"none", "minimal", "low", "medium", "high", "xhigh", "max"})
_AUTH_METHODS = frozenset({"api_credentials", "none"})
_ENV_NAME = re.compile(r"[A-Z][A-Z0-9_]{0,127}")
_MAX_RECORD = 65536


def _token(value):
    if type(value) is not str or re.fullmatch(r"[\x21-\x7e]{1,16384}", value) is None:
        raise ValueError("A nonempty printable API key without whitespace is required")
    return value


def _directory(path):
    if path.resolve(strict=True) != path or not path.is_dir():
        raise PermissionError("Credential directory is missing or redirected")
    for part in (path, *path.parents):
        if part.is_symlink() or getattr(part, "is_junction", lambda: False)():
            raise PermissionError("Credential path cannot contain links")
    if os.name == "posix":
        info = path.stat()
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise PermissionError("Credential directory must be private to the core account")
        trusted_ancestors(path.parent)
    elif os.name != "nt":
        raise PermissionError("Protected API credentials are unsupported on this platform")


def _file(info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise PermissionError("Credential record must be an ordinary unlinked file")
    if os.name == "posix" and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077):
        raise PermissionError("Credential record must be private to the core account")
    if info.st_size > _MAX_RECORD:
        raise PermissionError("Credential record exceeds its storage budget")


def _sync_directory(path):
    if os.name == "posix":
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _dpapi(data, entropy, *, decrypt=False):
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    buffers = [ctypes.create_string_buffer(value) for value in (data, entropy)]
    source, extra = (Blob(len(value), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
                     for value, buffer in zip((data, entropy), buffers))
    result = Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes, kernel.LocalFree.restype = [ctypes.c_void_p], ctypes.c_void_p
    function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.POINTER(Blob),
                         ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    function.restype = wintypes.BOOL
    if not function(ctypes.byref(source), None, ctypes.byref(extra), None, None, 1, ctypes.byref(result)):
        raise PermissionError("Core credential protection unavailable")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel.LocalFree(result.data)


class _ApiKeyStore:
    def __init__(self, root):
        self.root = Path(root).absolute()
        self.path = self.root / "api-key.json"

    def _prepare(self):
        missing = []
        candidate = self.root
        while not os.path.lexists(candidate):
            missing.append(candidate)
            candidate = candidate.parent
        _directory(candidate)
        for path in reversed(missing):
            try:
                path.mkdir(mode=0o700)
            except FileExistsError:
                pass
            _directory(path)
            _sync_directory(path.parent)
        _directory(self.root)

    def _entropy(self):
        return hashlib.sha256(str(self.root).encode("utf-8")).digest()

    def load(self):
        if not os.path.lexists(self.root):
            return None
        _directory(self.root)
        if not os.path.lexists(self.path):
            return None
        before = self.path.lstat()
        _file(before)
        descriptor = os.open(self.path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            opened = os.fstat(descriptor)
            _file(opened)
            if not os.path.samestat(before, opened):
                raise PermissionError("Credential record changed during access")
            raw = b""
            while len(raw) <= _MAX_RECORD:
                block = os.read(descriptor, min(8192, _MAX_RECORD + 1 - len(raw)))
                if not block:
                    break
                raw += block
            if len(raw) > _MAX_RECORD:
                raise PermissionError("Credential record exceeds its storage budget")
        finally:
            os.close(descriptor)
        try:
            value = json.loads(raw)
            if (type(value) is not dict or set(value) != {"version", "protection", "value"}
                    or type(value["version"]) is not int or value["version"] != 1
                    or type(value["value"]) is not str):
                raise ValueError("Invalid record")
            if os.name == "nt" and value["protection"] == "dpapi":
                decoded = _dpapi(base64.b64decode(value["value"], validate=True), self._entropy(), decrypt=True)
                return _token(decoded.decode("ascii"))
            if os.name == "posix" and value["protection"] == "posix":
                return _token(value["value"])
            raise ValueError("Wrong credential protection")
        except Exception:
            raise AuthRequired("api_credential_unavailable") from None

    def save(self, key, *, create_only=False):
        key = _token(key)
        self._prepare()
        if os.path.lexists(self.path):
            _file(self.path.lstat())
        if os.name == "nt":
            value = base64.b64encode(_dpapi(key.encode("ascii"), self._entropy())).decode("ascii")
            protection = "dpapi"
        else:
            value, protection = key, "posix"
        raw = json.dumps({"version": 1, "protection": protection, "value": value},
                         separators=(",", ":"), ensure_ascii=True).encode("ascii")
        temporary = self.root / (".api-key-" + uuid4().hex + ".tmp")
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            _directory(self.root)
            if os.path.lexists(self.path):
                _file(self.path.lstat())
            if create_only:
                # Link the fully flushed file without replacing a concurrent first save.
                os.link(temporary, self.path)
                temporary.unlink()
            else:
                os.replace(temporary, self.path)
            _sync_directory(self.root)
        finally:
            if temporary.exists():
                temporary.unlink()

    def remove(self):
        """Remove a saved key record if present, preserving private directory checks."""
        if not os.path.lexists(self.root):
            return False
        _directory(self.root)
        if not os.path.lexists(self.path):
            return False
        _file(self.path.lstat())
        self.path.unlink()
        _sync_directory(self.root)
        return True

    def __repr__(self):
        return "ApiKeyStore(credentials=<core-owned>)"


class CoreApiKeyAccess(_MemberModelPolicy):
    """Core-owned API-key or loopback no-auth model access, without OAuth."""

    _credential_ref = _CREDENTIAL
    endpoint = DeepSeekResponsesModel.endpoint

    def __init__(self, root, *, members, context, models, timeout_seconds=60,
                 max_context_bytes=MODEL_REQUEST_MAX_BYTES, max_response_bytes=MODEL_RESPONSE_MAX_BYTES,
                 max_event_bytes=None, max_result_bytes=None,
                 model_factory=DeepSeekResponsesModel, reasoning_effort="max", clock=time.time_ns,
                 auth_method="api_credentials", api_key_env=None, allow_env=False,
                 allowed_efforts=None):
        if allowed_efforts is None:
            allowed_efforts = getattr(model_factory, "allowed_efforts", ("none", "low", "high", "max"))
        valid_efforts = set(allowed_efforts) & (_VALID_EFFORTS | {None})
        if ((reasoning_effort is not None and type(reasoning_effort) is not str)
                or reasoning_effort not in valid_efforts):
            raise ValueError("Invalid core model reasoning effort")
        if auth_method not in _AUTH_METHODS:
            raise ValueError("Invalid core model authentication method")
        if api_key_env is not None and (type(api_key_env) is not str
                or (api_key_env and _ENV_NAME.fullmatch(api_key_env) is None)):
            raise ValueError("Invalid API key variable name")
        if type(allow_env) is not bool:
            raise ValueError("Invalid environment credential flag")
        if auth_method == "none" and allow_env:
            raise ValueError("Unauthenticated local connections cannot read environment keys")
        super().__init__(members=members, context=context, models=models,
            max_context_bytes=max_context_bytes, max_response_bytes=max_response_bytes,
            max_event_bytes=max_event_bytes, max_result_bytes=max_result_bytes,
            timeout_seconds=timeout_seconds, model_factory=model_factory, clock=clock)
        self._store = _ApiKeyStore(root)
        self._reasoning_effort = reasoning_effort
        self._auth_method = auth_method
        self._api_key_env = api_key_env or ""
        self._allow_env = allow_env
        adapter_ref = getattr(model_factory, "default_credential_ref", None)
        if isinstance(adapter_ref, str) and adapter_ref:
            self._credential_ref = adapter_ref
        else:
            self._credential_ref = _CREDENTIAL

    def _env_key(self):
        if not (self._allow_env and self._api_key_env):
            return None
        value = os.environ.get(self._api_key_env)
        if not value:
            return None
        try:
            return _token(value)
        except ValueError:
            return None

    def _load_key(self):
        # Core-owned saved key is the default. An opted-in host environment variable
        # takes precedence only when the operator explicitly enabled allow_env.
        env_key = self._env_key()
        if env_key is not None:
            return env_key
        return self._store.load()

    def credential_status(self):
        """Return FreeHand-style non-secret readiness metadata without contacting any provider."""
        if self._auth_method == "none":
            return {"state": "ready", "source": "none", "ready": True, "saved": False, "variable": ""}
        saved = False
        try:
            saved = self._store.load() is not None
        except Exception:
            saved = False
        env_ready = self._env_key() is not None
        if env_ready:
            source = "environment"
        elif saved:
            source = "saved"
        else:
            source = ""
        ready = bool(source)
        return {
            "state": "ready" if ready else "auth_required",
            "source": source,
            "ready": ready,
            "saved": saved,
            "variable": self._api_key_env,
        }

    def status(self):
        """Inspect local credential availability; never contact the provider."""
        return {"state": self.credential_status()["state"]}

    def set_key(self, value, *, create_only=False):
        """Install an operator-supplied key; blank input never clears a valid key."""
        if self._auth_method == "none":
            raise ValueError("An API-key connection is required")
        self._store.save(value, create_only=create_only)
        return {"state": "ready"}

    def remove_key(self):
        """Remove a saved key from the core-private store; never modifies host env."""
        if self._auth_method == "none":
            raise ValueError("An API-key connection is required")
        removed = self._store.remove()
        return {"state": self.status()["state"], "removed": removed}

    def catalog(self):
        """Read model identifiers with the configured operator credential only."""
        catalog = getattr(self._model(), "catalog", None)
        if not callable(catalog):
            raise ModelStepError("model_catalog_unsupported")
        return catalog()

    def _model(self):
        broker = CredentialBroker(clock=self._clock)
        if self._auth_method != "none":
            broker.register_api(_CREDENTIAL, self._load_key)
            if _LEGACY_DEEPSEEK_CREDENTIAL != _CREDENTIAL:
                broker.register_api(_LEGACY_DEEPSEEK_CREDENTIAL, self._load_key)
            adapter_ref = getattr(self._model_factory, "default_credential_ref", None)
            if isinstance(adapter_ref, str) and adapter_ref and adapter_ref not in {
                    _CREDENTIAL, _LEGACY_DEEPSEEK_CREDENTIAL}:
                broker.register_api(adapter_ref, self._load_key)
        return self._model_factory(broker, reasoning_effort=self._reasoning_effort)

    def __repr__(self):
        return "CoreApiKeyAccess(credentials=<core-owned>)"
