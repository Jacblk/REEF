"""Abortable stdlib urllib HTTP/HTTPS transport helpers.

Adapted from microsoft/FreeHand (src/freehand/runtime/providers.py), MIT License,
Copyright (c) Microsoft Corporation. See THIRD_PARTY_NOTICES.md.

Hardened for REEF:
- Standard library only, compatible with Python 3.11 through 3.14.
- Disables HTTP redirects by default so credentials are never forwarded across redirects.
- Tracks both pre-TLS TCP sockets and TLS-wrapped sockets so cancellation wakes blocked
  connect/handshake/recv calls immediately without waiting for socket timeouts.
"""

from __future__ import annotations

import http.client
import socket
import ssl
import threading
import urllib.error
import urllib.request
from typing import Any, Callable


def abort_socket(sock: Any) -> None:
    """Wake a thread blocked in connect/handshake/recv without waiting for a timeout."""
    if sock is None:
        return
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        try:
            sock.close()
        except OSError:
            pass


class SocketTracker:
    """Track live sockets for one in-flight call so cancellation cuts it immediately."""

    def __init__(
        self,
        *,
        cancelled: Callable[[], bool] | None = None,
        on_abort_hook: Callable[[Callable[[], None] | None], Any] | None = None,
    ) -> None:
        self._cancelled = cancelled
        self._on_abort_hook = on_abort_hook
        self._lock = threading.Lock()
        self._socks: list[Any] = []
        self._aborted = False

    @property
    def is_aborted(self) -> bool:
        with self._lock:
            return self._aborted or bool(self._cancelled and self._cancelled())

    def track(self, sock: Any) -> Any:
        """Register *sock* or immediately abort it if cancellation has already fired."""
        if sock is None:
            return sock
        with self._lock:
            if self._aborted or (self._cancelled is not None and self._cancelled()):
                self._aborted = True
                abort_socket(sock)
                raise OSError("cancelled")
            if sock not in self._socks:
                self._socks.append(sock)
        return sock

    def abort(self) -> None:
        """Mark the call aborted and shut down every tracked socket."""
        with self._lock:
            self._aborted = True
            live = list(self._socks)
        for sock in live:
            abort_socket(sock)

    def __enter__(self) -> SocketTracker:
        if self._on_abort_hook is not None:
            self._on_abort_hook(self.abort)
        return self

    def __exit__(self, *_: Any) -> None:
        if self._on_abort_hook is not None:
            self._on_abort_hook(None)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject HTTP redirects instead of silently forwarding headers or credentials."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        raise urllib.error.HTTPError(req.full_url, code, f"Redirect disabled ({msg})", headers, fp)


def abortable_opener(
    tracker: SocketTracker,
    *,
    ssl_context: ssl.SSLContext | None = None,
    allow_redirects: bool = False,
) -> urllib.request.OpenerDirector:
    """Build a urllib OpenerDirector whose sockets are registered with *tracker*.

    Only passes ``context`` (never deprecated ``check_hostname``) to ``HTTPSConnection``,
    preserving compatibility across Python 3.11 through 3.14.
    """

    def wrap_create(orig: Callable[..., Any]) -> Callable[..., Any]:
        def create(*args: Any, **kwargs: Any) -> Any:
            return tracker.track(orig(*args, **kwargs))

        return create

    class _HTTPConn(http.client.HTTPConnection):
        def connect(self) -> None:
            self._create_connection = wrap_create(self._create_connection)
            super().connect()

    class _HTTPSConn(http.client.HTTPSConnection):
        def connect(self) -> None:
            self._create_connection = wrap_create(self._create_connection)
            super().connect()
            tracker.track(self.sock)

    class _HTTPHandler(urllib.request.HTTPHandler):
        def http_open(self, req: urllib.request.Request) -> Any:
            return self.do_open(_HTTPConn, req)

    class _HTTPSHandler(urllib.request.HTTPSHandler):
        def https_open(self, req: urllib.request.Request) -> Any:
            return self.do_open(_HTTPSConn, req, context=self._context)

    handlers: list[Any] = [_HTTPHandler(), _HTTPSHandler(context=ssl_context)]
    if not allow_redirects:
        handlers.append(_NoRedirectHandler())
    return urllib.request.build_opener(*handlers)
