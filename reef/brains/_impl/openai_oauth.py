"""Reef-owned Sign in with ChatGPT registration and protected OAuth storage.

Only documented public OpenAI endpoints are used. No native Codex credential is
read. Identity verification deliberately accepts only RS256 OpenAI signing keys;
unsupported signing algorithms fail closed. Refreshes run explicitly through the
existing CredentialBroker, under a profile-wide process lock.
"""

import base64
from contextlib import contextmanager
import ctypes
import errno
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import re
import secrets
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import UUID, uuid4

from reef._foundation import safe_directory
from reef.brains._impl.auth import AuthRequired, CredentialBroker, RefreshUnknown
from reef.brains._impl.model import _exchange, _json_object, _invalid_number


ISSUER = "https://auth.openai.com"
AUTHORIZE = ISSUER + "/api/accounts/authorize"
TOKEN = ISSUER + "/api/accounts/oauth/token"
RESOURCE = "https://api.openai.com/v1"
SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
_REQUIRED = {"openid", "offline_access", "resource.invoke", "chatgpt.tokens.use.direct"}
_TOKEN_ERRORS = {"invalid_grant", "invalid_client", "invalid_refresh_token", "token_expired",
                 "refresh_token_expired", "refresh_token_invalidated", "refresh_token_reused",
                 "access_denied", "invalid_scope", "invalid_request", "unauthorized_client"}
_MAINTENANCE_WAIT_SECONDS = 120


def _json(data):
    return json.loads(data, object_pairs_hook=_json_object, parse_constant=_invalid_number)


def _http(method, url, body=None, headers=None):
    endpoint = urlsplit(url)
    if endpoint.scheme != "https" or endpoint.hostname not in {"auth.openai.com", "api.openai.com"}:
        raise AuthRequired("untrusted_oauth_endpoint")
    status, payload = _exchange(endpoint, body, headers or {},
                                {"timeout_seconds": 30, "max_response_bytes": 262144},
                                lambda *args: True, {}, method=method, read_error_body=True)
    if status != 200:
        try:
            error = _json(payload).get("error")
            code = error.get("code") if type(error) is dict else error
            if code in _TOKEN_ERRORS:
                raise AuthRequired("oauth_" + code)
        except (ValueError, TypeError, AttributeError, UnicodeError):
            pass
        raise AuthRequired("oauth_http_%d" % status)
    if not payload.strip():
        return {}
    try:
        value = _json(payload)
        if type(value) is not dict:
            raise ValueError()
        return value
    except (ValueError, UnicodeError, TypeError):
        raise AuthRequired("oauth_response_invalid") from None


def _b64(value):
    if type(value) is not str or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError("Invalid base64url")
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _encode(value):
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def verify_id_token(token, *, client_id, nonce, jwks, now=None):
    """Verify an RS256 ID token, then its OIDC identity and attempt binding.

    RSA verification implements the exact EMSA-PKCS1-v1_5 SHA-256 encoding,
    including the complete padding string; no private-key operation is used.
    """
    try:
        if type(token) is not str or len(token) > 32768:
            raise ValueError()
        header64, claims64, signature64 = token.split(".")
        header, claims = _json(_b64(header64)), _json(_b64(claims64))
        if (type(header) is not dict or type(claims) is not dict or header.get("alg") != "RS256"
                or not isinstance(header.get("kid"), str) or header.get("crit")):
            raise ValueError()
        matches = [key for key in jwks["keys"] if key.get("kid") == header["kid"]
                   and key.get("kty") == "RSA" and key.get("use", "sig") == "sig"
                   and key.get("alg", "RS256") == "RS256"]
        if len(matches) != 1:
            raise ValueError()
        key = matches[0]
        modulus, exponent = int.from_bytes(_b64(key["n"]), "big"), int.from_bytes(_b64(key["e"]), "big")
        signature = _b64(signature64)
        width = (modulus.bit_length() + 7) // 8
        if not 2048 <= modulus.bit_length() <= 8192 or exponent < 3 or exponent % 2 == 0 or exponent > 2 ** 32:
            raise ValueError()
        if len(signature) != width or int.from_bytes(signature, "big") >= modulus:
            raise ValueError()
        digest_info = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(
            (header64 + "." + claims64).encode("ascii")).digest()
        expected = b"\x00\x01" + b"\xff" * (width - len(digest_info) - 3) + b"\x00" + digest_info
        verified = pow(int.from_bytes(signature, "big"), exponent, modulus).to_bytes(width, "big")
        if not hmac.compare_digest(verified, expected):
            raise ValueError()
        now = time.time() if now is None else now
        if claims.get("iss") != ISSUER or type(claims.get("sub")) is not str or not claims["sub"]:
            raise ValueError()
        audience = claims.get("aud")
        if audience != client_id and (type(audience) is not list or client_id not in audience):
            raise ValueError()
        if type(audience) is list and len(audience) > 1 and claims.get("azp") != client_id:
            raise ValueError()
        if "azp" in claims and claims["azp"] != client_id:
            raise ValueError()
        if type(claims.get("exp")) not in (int, float) or not math.isfinite(claims["exp"]) or claims["exp"] <= now:
            raise ValueError()
        if "nbf" in claims and (type(claims["nbf"]) not in (int, float) or claims["nbf"] > now + 30):
            raise ValueError()
        if nonce is not None and (type(claims.get("nonce")) is not str or
                                  not hmac.compare_digest(claims["nonce"], nonce)):
            raise ValueError()
        return claims
    except (ValueError, TypeError, KeyError, OverflowError, UnicodeError):
        raise AuthRequired("id_token_rejected") from None


def _protect(data, *, decrypt=False):
    if os.name != "nt":
        return data
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    result = Blob()
    library = ctypes.WinDLL("crypt32", use_last_error=True)
    function = library.CryptUnprotectData if decrypt else library.CryptProtectData
    # CRYPTPROTECT_UI_FORBIDDEN; Windows protects for the current user, not machine.
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise OSError("Protected credential storage unavailable")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.WinDLL("kernel32").LocalFree(result.data)


class _ProfileLock:
    def __init__(self, path):
        self.path, self.file = path, None

    def acquire(self, *, wait_seconds=0):
        if self.path.is_symlink():
            raise ValueError("Redirected credential lock")
        self.file = open(self.path, "a+b")
        try:
            if self.file.tell() == 0:
                self.file.write(b"0")
                self.file.flush()
            self.file.seek(0)
            deadline = time.monotonic() + wait_seconds
            while True:
                try:
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return
                except OSError as error:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or error.errno not in {errno.EACCES, errno.EAGAIN}:
                        raise RefreshUnknown("oauth_profile_busy") from None
                    time.sleep(min(.025, remaining))
        except BaseException:
            self.release()
            raise

    def release(self):
        if self.file is not None:
            self.file.close()
            self.file = None


class OpenAIPlanOAuth:
    """One independently labeled account registration in a protected profile.

    Use a distinct profile for every account/workspace registration. Identity is
    pinned after first sign-in; returning sign-in cannot overwrite another user.
    """

    def __init__(self, directory, *, request=_http, clock=time.time_ns, host_id=None):
        if host_id is not None:
            try:
                if (type(host_id) is not str or not host_id.startswith("urn:uuid:")
                        or str(UUID(host_id[9:])) != host_id[9:]):
                    raise ValueError()
            except (ValueError, AttributeError):
                raise ValueError("A canonical host identity is required") from None
        path = Path(directory).absolute()
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.directory = safe_directory(path)
        if os.name != "nt":
            os.chmod(path, 0o700)
        self._request, self.clock = request, clock
        self._path = path / "oauth.protected"
        self._thread_lock = threading.RLock()
        self._active_lock = None
        with self.locked():
            value = self._read()
            if value is None:
                self._write({"schema": 1, "ext_agent_host_id": host_id or "urn:uuid:" + str(uuid4())})
            elif host_id is not None and value.get("ext_agent_host_id") != host_id:
                raise AuthRequired("oauth_host_mismatch")

    @contextmanager
    def locked(self):
        deadline = time.monotonic() + _MAINTENANCE_WAIT_SECONDS
        if not self._thread_lock.acquire(timeout=_MAINTENANCE_WAIT_SECONDS):
            raise RefreshUnknown("oauth_profile_busy")
        try:
            if self._active_lock is not None:
                yield
                return
            # Normal reads and explicit refresh wait for each other. Login holds
            # only oauth.lock, so an interactive ceremony still fails fast here.
            maintenance = _ProfileLock(self.directory / "oauth-maintenance.lock")
            lock = _ProfileLock(self.directory / "oauth.lock")
            try:
                maintenance.acquire(wait_seconds=max(0, deadline - time.monotonic()))
                lock.acquire()
                self._active_lock = lock
                yield
            finally:
                self._active_lock = None
                lock.release()
                maintenance.release()
        finally:
            self._thread_lock.release()

    def _read(self):
        if self._path.is_symlink():
            raise ValueError("Redirected credential record")
        if not self._path.exists():
            return None
        if self._path.stat().st_size > 131072:
            raise ValueError("Credential record too large")
        value = _json(_protect(self._path.read_bytes(), decrypt=True))
        if type(value) is not dict or value.get("schema") != 1:
            raise ValueError("Invalid credential record")
        return value

    def _write(self, value):
        if self._path.is_symlink():
            raise ValueError("Redirected credential record")
        data = _protect(json.dumps(value, separators=(",", ":")).encode("utf-8"))
        temporary = self.directory / (".oauth-" + secrets.token_hex(12))
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as output:
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, self._path)
            if os.name != "nt":
                os.chmod(self._path, 0o600)
                descriptor = os.open(self.directory, os.O_RDONLY)
                try:
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
        finally:
            temporary.unlink(missing_ok=True)

    def _load(self):
        with self.locked():
            value = self._read()
            return value if value and value.get("access_token") else None

    def status(self):
        with self.locked():
            value = self._read()
            result = {"state": "auth_required", "application": "Reef",
                      "reason": value.get("auth_failure", "credential_missing")}
            if value.get("client_id"):
                result["client_id"] = value["client_id"]
            if value.get("email"):
                result["account"] = value["email"]
            if value.get("reef_refresh_state") == "pending":
                result.update(state="unknown", reason="credential_exchange_unconfirmed")
            elif value.get("access_token"):
                if value.get("expires_ns", 0) > self.clock():
                    result.update(state="ready", reason=None)
                else:
                    result["reason"] = "credential_expired"
            return result

    def identity(self):
        """Return a non-secret domain derived only from a verified saved identity.

        Alias labels, registration client IDs and browser profiles are not
        account identities. One provider subject conservatively shares one
        ownership domain even when registered under several local labels.
        """
        with self.locked():
            record = self._read()
            if record.get("issuer") != ISSUER or not record.get("subject"):
                return None
            identity = json.dumps([ISSUER, record["subject"]], separators=(",", ":")).encode("utf-8")
            return {"provider": "openai", "account_identity": hashlib.sha256(identity).hexdigest()}

    def host_identity(self):
        """Return the stable, non-secret host label for another registration."""
        with self.locked():
            return self._read()["ext_agent_host_id"]

    def bind(self, broker, credential_ref="reef-openai-plan"):
        with self.locked():
            record = self._read()
            if not record.get("subject"):
                raise AuthRequired("credential_missing")
            broker.register_oauth(credential_ref, load=self._load, save=self._write,
                                  refresh=self._refresh_record, expected_subject=record["subject"],
                                  refresh_lock=self.locked)
        return credential_ref

    def refresh(self, *, refresh_window_seconds=30):
        broker = CredentialBroker(clock=self.clock, refresh_window_seconds=refresh_window_seconds)
        with self.locked():
            record = self._read()
            if not record.get("subject"):
                return {"state": "auth_required", "reason": "credential_missing"}
            broker.register_oauth("profile", load=self._load, save=self._write,
                                  refresh=self._refresh_record, expected_subject=record["subject"])
            result = broker.refresh("profile")
            failure = self._read().get("auth_failure")
            if result["state"] == "auth_required" and failure:
                result["reason"] = failure
            return result

    def _claims(self, token, client_id, nonce):
        configuration = self._request("GET", ISSUER + "/.well-known/openid-configuration")
        if configuration.get("issuer") != ISSUER:
            raise AuthRequired("oauth_issuer_rejected")
        jwks_url = configuration.get("jwks_uri")
        if (type(jwks_url) is not str or urlsplit(jwks_url).scheme != "https"
                or urlsplit(jwks_url).netloc != "auth.openai.com"):
            raise AuthRequired("oauth_jwks_rejected")
        keys = self._request("GET", jwks_url)
        return verify_id_token(token, client_id=client_id, nonce=nonce, jwks=keys,
                               now=self.clock() / 1_000_000_000)

    def _record(self, response, old, *, client_id, nonce, first=False):
        if type(response) is not dict or str(response.get("token_type", "")).lower() != "bearer":
            raise AuthRequired("oauth_token_response_rejected")
        scopes = response.get("scope")
        scopes = scopes.split() if type(scopes) is str else old.get("scopes", []) if not first else []
        if not _REQUIRED <= set(scopes):
            raise AuthRequired("chatgpt_plan_permission_missing")
        token = response.get("id_token")
        if first or token is not None:
            claims = self._claims(token, client_id, nonce)
            if old.get("subject") and claims["sub"] != old["subject"]:
                raise AuthRequired("credential_subject_mismatch")
        else:
            claims = {"sub": old["subject"], "email": old.get("email")}
            token = old["id_token"]
        expiry = response.get("expires_in")
        if type(expiry) is not int or not 1 <= expiry <= 604800:
            raise AuthRequired("credential_expiry_invalid")
        for name in ("access_token", "refresh_token"):
            if type(response.get(name)) is not str or not re.fullmatch(r"[\x21-\x7e]{1,16384}", response[name]):
                raise AuthRequired("credential_invalid")
        return {"schema": 1, "issuer": ISSUER, "subject": claims["sub"],
                "email": claims.get("email"), "client_id": client_id,
                "ext_agent_host_id": old["ext_agent_host_id"], "id_token": token,
                "access_token": response["access_token"], "refresh_token": response["refresh_token"],
                "token_type": "Bearer", "scopes": sorted(set(scopes)),
                "expires_ns": self.clock() + expiry * 1_000_000_000}

    def _refresh_record(self, record):
        try:
            response = self._request("POST", TOKEN, urlencode({"grant_type": "refresh_token",
                "client_id": record["client_id"], "refresh_token": record["refresh_token"],
                "resource": RESOURCE}).encode("ascii"), {"Content-Type": "application/x-www-form-urlencoded"})
        except AuthRequired as error:
            if str(error) in {"oauth_" + code for code in ("invalid_grant", "invalid_refresh_token",
                    "token_expired", "refresh_token_expired", "refresh_token_invalidated", "refresh_token_reused")}:
                retained = {key: value for key, value in record.items() if key not in {
                    "access_token", "refresh_token", "id_token", "expires_ns", "reef_refresh_state"}}
                retained["auth_failure"] = str(error)
                self._write(retained)
            raise
        return self._record(response, record, client_id=record["client_id"], nonce=None)

    def logout(self):
        """Revoke the saved refresh token when possible, then clear OAuth tokens.

        Adapted from microsoft/FreeHand (src/freehand/runtime/auth.py), MIT License.
        Preserves the issued ``client_id`` and ``ext_agent_host_id`` so returning
        sign-in keeps the same application registration.
        """
        with self.locked():
            record = self._read() or {}
            refresh_token = record.get("refresh_token")
            client_id = record.get("client_id")
            if not refresh_token or not client_id:
                cleared = {key: value for key, value in record.items() if key not in {
                    "access_token", "refresh_token", "id_token", "expires_ns",
                    "reef_refresh_state", "auth_failure"}}
                if cleared != record:
                    self._write(cleared)
                return {"state": "auth_required", "revoked": True}
            revoked = False
            for attempt in range(3):
                try:
                    discovery = self._request("GET", ISSUER + "/.well-known/openid-configuration")
                    endpoint = discovery.get("revocation_endpoint") if type(discovery) is dict else None
                    if type(endpoint) is not str or not endpoint:
                        break
                    self._request("POST", endpoint, urlencode({
                        "token": refresh_token, "token_type_hint": "refresh_token",
                        "client_id": client_id}).encode("ascii"),
                        {"Content-Type": "application/x-www-form-urlencoded"})
                    revoked = True
                    break
                except AuthRequired as error:
                    message = str(error)
                    if message.startswith("oauth_http_"):
                        try:
                            code = int(message.split("_")[-1])
                        except ValueError:
                            break
                        if code < 500:
                            break
                    else:
                        break
                except Exception:
                    pass
                if attempt < 2:
                    time.sleep(0.1 * (attempt + 1))
            retained = {key: value for key, value in record.items() if key not in {
                "access_token", "refresh_token", "id_token", "expires_ns",
                "reef_refresh_state", "auth_failure"}}
            self._write(retained)
            return {"state": "auth_required", "revoked": revoked}

    def begin_login(self, *, port=0):
        return LoginAttempt(self, port=port)


class LoginAttempt:
    """A live loopback callback; call finish() or close() to release it.

    The authorization URL may contain an ID-token hint on returning sign-in:
    open it directly in the browser, never put it in logs or support output.
    """

    def __init__(self, profile, *, port=0):
        self.profile = profile
        self._lock = _ProfileLock(profile.directory / "oauth.lock")
        self._lock.acquire()
        self._closed = False
        self._lifecycle = threading.RLock()
        self._finishing = False
        self._cancelled = False
        self._committed = False
        self._ready = threading.Event()
        self._callback = None
        self._server = None
        try:
            self._old = profile._read()
            self._state, self._nonce, self._verifier = (secrets.token_urlsafe(32) for _ in range(3))
            owner = self

            class Handler(BaseHTTPRequestHandler):
                def setup(self):
                    super().setup()
                    self.connection.settimeout(2)

                def do_GET(self):
                    status = 400
                    message = b"Sign-in callback rejected."
                    try:
                        parsed = urlsplit(self.path)
                        query = parse_qs(parsed.query, strict_parsing=True)
                        if (parsed.path == "/auth/start" and query.get("state") == [owner._state]
                                and not owner._ready.is_set()):
                            self.send_response(302)
                            self.send_header("Location", owner.authorization_url)
                            self.send_header("Cache-Control", "no-store")
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return
                        if parsed.path != "/auth/callback" or len(self.path) > 16384 or any(len(v) != 1 for v in query.values()):
                            raise ValueError()
                        state = query.get("state", [""])[0]
                        if not hmac.compare_digest(state, owner._state) or owner._ready.is_set():
                            raise ValueError()
                        owner._callback = {key: value[0] for key, value in query.items()}
                        owner._ready.set()
                        status, message = 200, b"Callback received by Reef. You may return to Reef."
                    except (ValueError, TypeError):
                        pass
                    self.send_response(status)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(message)))
                    self.end_headers()
                    self.wfile.write(message)

                def log_message(self, *args):
                    pass

            self._server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            self._server.daemon_threads = True
            self._server.timeout = .2
            self._thread = threading.Thread(target=self._server.serve_forever,
                                            kwargs={"poll_interval": .1}, daemon=True)
            self._thread.start()
            self.redirect_uri = "http://127.0.0.1:%s/auth/callback" % self._server.server_port
            query = {"client_id": self._old.get("client_id", "dynamic_agent_client"),
                     "ext_agent_host_id": self._old["ext_agent_host_id"], "response_type": "code",
                     "redirect_uri": self.redirect_uri, "scope": SCOPES, "resource": RESOURCE,
                     "state": self._state, "nonce": self._nonce, "code_challenge_method": "S256",
                     "code_challenge": _encode(hashlib.sha256(self._verifier.encode("ascii")).digest())}
            if not self._old.get("client_id"):
                query["agent_name_hint"] = "Reef"
            elif self._old.get("id_token"):
                query["id_token_hint"] = self._old["id_token"]
            self.authorization_url = AUTHORIZE + "?" + urlencode(query)
            self.public_url = "http://127.0.0.1:%s/auth/start?%s" % (
                self._server.server_port, urlencode({"state": self._state}))
        except Exception:
            self.close()
            raise

    def finish(self, timeout_seconds=180):
        with self._lifecycle:
            if self._cancelled:
                raise AuthRequired("login_cancelled")
            if self._closed or self._finishing:
                raise AuthRequired("login_attempt_closed")
            self._finishing = True
        try:
            if not self._ready.wait(timeout_seconds):
                raise AuthRequired("login_callback_timeout")
            with self._lifecycle:
                if self._cancelled:
                    raise AuthRequired("login_cancelled")
            callback = self._callback
            if callback.get("error"):
                raise AuthRequired("oauth_access_denied" if callback["error"] == "access_denied" else "oauth_callback_error")
            client_id = callback.get("client_id", self._old.get("client_id"))
            if (type(client_id) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", client_id)
                    or client_id == "dynamic_agent_client" or not callback.get("code")
                    or self._old.get("client_id") and client_id != self._old["client_id"]):
                raise AuthRequired("oauth_client_rejected")
            # Keep the issued registration if a one-shot code exchange is lost.
            with self._lifecycle:
                if self._cancelled:
                    raise AuthRequired("login_cancelled")
                self._old["client_id"] = client_id
                self.profile._write(self._old)
            response = self.profile._request("POST", TOKEN, urlencode({"grant_type": "authorization_code",
                "client_id": client_id, "code": callback["code"], "code_verifier": self._verifier,
                "redirect_uri": self.redirect_uri, "resource": RESOURCE}).encode("ascii"),
                {"Content-Type": "application/x-www-form-urlencoded"})
            record = self.profile._record(response, self._old, client_id=client_id, nonce=self._nonce, first=True)
            with self._lifecycle:
                if self._cancelled:
                    raise AuthRequired("login_cancelled")
                self.profile._write(record)
                self._committed = True
            return {"state": "ready", "application": "Reef", "client_id": client_id,
                    "account": record.get("email")}
        except (AuthRequired, RefreshUnknown):
            raise
        except Exception:
            raise RefreshUnknown("login_unconfirmed") from None
        finally:
            self._release()

    def cancel(self):
        """Fence credential commitment and wake a waiting finish call.

        True means cancellation won the race with the protected credential
        write. A network exchange already in flight may finish, but cannot
        replace saved credentials after cancellation. Its profile lock remains
        held until finish releases it. False means commitment already won.
        """
        with self._lifecycle:
            if self._committed:
                return False
            self._cancelled = True
            self._ready.set()
            finishing = self._finishing
        if not finishing:
            self._release()
        return True

    def close(self):
        self.cancel()

    def _release(self):
        with self._lifecycle:
            if self._closed:
                return
            self._closed = True
        if self._server is not None:
            if hasattr(self, "_thread") and self._thread.is_alive():
                self._server.shutdown()
            self._server.server_close()
        self._lock.release()

    def __repr__(self):
        return "LoginAttempt(application='Reef', credentials=<redacted>)"
