"""Sliding-window call limits: a safety net against runaway agent loops (Phase 6).

Two windows of 60 seconds: every tool call, process-wide, and executed writes (LOW and above,
not previews or dry runs) per cloud. A limit of 0 disables its window. A refused call fails with
``rate_limited`` (retryable) and says when to retry; it never reaches OpenStack.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable, Hashable

from openstack_mcp.core.errors import ErrorCategory, ToolError

WINDOW_SECONDS = 60.0


class RateLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._hits: dict[Hashable, deque[float]] = {}
        self._lock = threading.Lock()

    def check(self, key: Hashable, limit: int, what: str) -> None:
        """Refuse if one more event under ``key`` would exceed ``limit``; records nothing."""
        self._take(key, limit, what, record=False)

    def acquire(self, key: Hashable, limit: int, what: str) -> None:
        """Count one event under ``key``, or refuse if ``limit`` would be exceeded."""
        self._take(key, limit, what, record=True)

    def _take(self, key: Hashable, limit: int, what: str, *, record: bool) -> None:
        if limit <= 0:
            return
        now = self._clock()
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= now - WINDOW_SECONDS:
                hits.popleft()
            if len(hits) >= limit:
                retry = max(1, math.ceil(hits[0] + WINDOW_SECONDS - now))
                raise ToolError(
                    ErrorCategory.RATE_LIMITED,
                    f"More than {limit} {what} per minute; nothing was sent to OpenStack. "
                    f"Retry in {retry} s.",
                    details={"retry_after_seconds": retry},
                )
            if record:
                hits.append(now)
