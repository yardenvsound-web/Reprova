"""Keep the runner alive through short outages (09.12.2026: it crashed on an expired JWT and on network drops).

A transient error (network down, connection reset, expired session) must not end the process:
the loop waits, signs in again, and carries on. Anything else still ends it, as before.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable

log = logging.getLogger("reprova_runner")

EXPIRED_CODES = {"PGRST301", "PGRST303"}   # PostgREST: JWT invalid / JWT expired


def is_auth_expired(exc: BaseException) -> bool:
    """The session's access token is no longer accepted: signing in again fixes it."""
    code = getattr(exc, "code", None)
    message = str(getattr(exc, "message", "") or exc).lower()
    if code in EXPIRED_CODES or "jwt expired" in message:
        return True
    name = type(exc).__name__
    return name in ("AuthSessionMissingError", "AuthInvalidJwtError")


def is_transient(exc: BaseException) -> bool:
    """An error that waiting and retrying can fix: network trouble or an expired session."""
    if is_auth_expired(exc):
        return True
    try:
        import httpx
        if isinstance(exc, httpx.TransportError):   # ConnectError, ConnectTimeout, ReadTimeout, reset...
            return True
    except ImportError:   # pragma: no cover
        pass
    if type(exc).__name__ == "AuthRetryableError":
        return True
    return isinstance(exc, (ConnectionError, TimeoutError))


class Recovery:
    """Runs one loop step; on a transient error waits (5 s, doubling, at most 5 min) and signs in again."""

    def __init__(self, reauth: Callable[[], Any], sleep: Callable[[float], None] = time.sleep,
                 base: float = 5.0, cap: float = 300.0):
        self.reauth = reauth
        self.sleep = sleep
        self.base = base
        self.cap = cap
        self.failures = 0

    def wait_seconds(self) -> float:
        return min(self.cap, self.base * 2 ** (self.failures - 1))

    def run(self, step: Callable[[], Any]) -> tuple[bool, Any]:
        """(True, result) when the step ran; (False, None) after a transient error was handled."""
        try:
            result = step()
        except Exception as exc:
            if not is_transient(exc):
                raise
            self.failures += 1
            wait = self.wait_seconds()
            log.warning("transient error (%s: %s); retry %d in %.0fs",
                        type(exc).__name__, str(exc)[:200], self.failures, wait)
            self.sleep(wait)
            self._reauth()
            return False, None
        self.failures = 0
        return True, result

    def _reauth(self) -> None:
        # After any outage the token may have expired too (the refresh timer does not run while the Mac sleeps).
        try:
            self.reauth()
            log.info("signed in again")
        except Exception as exc:
            if not is_transient(exc):
                raise
            log.warning("sign-in again failed (%s); will retry", type(exc).__name__)
