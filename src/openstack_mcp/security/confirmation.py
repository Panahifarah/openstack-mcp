"""Single-use confirmation tokens for HIGH-risk operations.

A token binds the tool name, the canonical arguments (minus the token itself), the resolved
scope and an expiry. It proves the server produced a preview for exactly this call. It does
not prove that a human approved; see docs/security/security-model.md.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any

from openstack_mcp.core.errors import ErrorCategory, ToolError
from openstack_mcp.core.scope import ExecutionScope

EXCLUDED_ARGS = frozenset({"confirmation_token", "dry_run"})


def _canonical(tool: str, args: Mapping[str, Any], scope: ExecutionScope) -> bytes:
    payload = {
        "tool": tool,
        "args": {k: v for k, v in sorted(args.items()) if k not in EXCLUDED_ARGS},
        "scope": list(scope.key()),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()


def _invalid() -> ToolError:
    return ToolError(
        ErrorCategory.CONFIRMATION_INVALID,
        "The confirmation token is invalid, expired, already used, or was issued for "
        "different arguments or scope. Call the tool again without confirmation_token to "
        "get a fresh preview.",
    )


class ConfirmationManager:
    def __init__(self, ttl_seconds: int, clock: Callable[[], float] = time.time) -> None:
        self._key = secrets.token_bytes(32)
        self._ttl = ttl_seconds
        self._clock = clock
        self._used: dict[str, float] = {}
        self._lock = threading.Lock()

    @property
    def ttl_seconds(self) -> int:
        return self._ttl

    def issue(self, tool: str, args: Mapping[str, Any], scope: ExecutionScope) -> str:
        expires = int(self._clock()) + self._ttl
        nonce = secrets.token_urlsafe(12)
        mac = self._mac(tool, args, scope, expires, nonce)
        raw = f"{expires}.{nonce}.{mac}".encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    def verify(self, token: str, tool: str, args: Mapping[str, Any], scope: ExecutionScope) -> None:
        """Check the token and mark it used."""
        self.consume(self.check(token, tool, args, scope))

    def check(self, token: str, tool: str, args: Mapping[str, Any], scope: ExecutionScope) -> str:
        """Check the token without using it up; returns its nonce for consume().

        Lets the server ask the human (elicitation) before the token is spent: a client that
        has to come back with the answer repeats the call with the same token.
        """
        invalid = _invalid()
        try:
            padded = token + "=" * (-len(token) % 4)
            expires_s, nonce, mac = base64.urlsafe_b64decode(padded).decode().split(".", 2)
            expires = int(expires_s)
        except (ValueError, UnicodeDecodeError):
            raise invalid from None
        if expires < self._clock():
            raise invalid
        expected = self._mac(tool, args, scope, expires, nonce)
        if not hmac.compare_digest(expected, mac):
            raise invalid
        with self._lock:
            if nonce in self._used:
                raise invalid
        return f"{expires}.{nonce}"

    def consume(self, handle: str) -> None:
        """Mark a checked token used; a second use of the same token fails."""
        expires_s, nonce = handle.split(".", 1)
        now = self._clock()
        with self._lock:
            self._used = {n: e for n, e in self._used.items() if e >= now}
            if nonce in self._used:
                raise _invalid()
            self._used[nonce] = int(expires_s)

    def _mac(
        self,
        tool: str,
        args: Mapping[str, Any],
        scope: ExecutionScope,
        expires: int,
        nonce: str,
    ) -> str:
        msg = _canonical(tool, args, scope) + f"|{expires}|{nonce}".encode()
        return hmac.new(self._key, msg, hashlib.sha256).hexdigest()
