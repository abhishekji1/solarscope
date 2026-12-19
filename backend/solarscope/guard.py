"""Abuse protection for the public deployment: per-IP rate limits, a daily budget for outbound
weather/PVGIS calls, and an optional shared access code. All in-memory (single process)."""
from __future__ import annotations

import hmac
import os
import threading
import time
from collections import OrderedDict, deque
from datetime import UTC, datetime

from fastapi import HTTPException, Request

TRUSTED_PROXY_HOPS = int(os.getenv("TRUSTED_PROXY_HOPS", "1"))


def client_ip(request: Request) -> str:
    """Client address for rate limiting.

    Proxies *append* the peer they saw to X-Forwarded-For, so the left-most entries are whatever the
    client sent (spoofable). With N trusted proxies in front of the app, the real client is the N-th
    entry from the right. TRUSTED_PROXY_HOPS=0 ignores the header (direct exposure).
    """
    fwd = request.headers.get("x-forwarded-for")
    if fwd and TRUSTED_PROXY_HOPS > 0:
        hops = [h.strip() for h in fwd.split(",") if h.strip()]
        if hops:
            return hops[max(0, len(hops) - TRUSTED_PROXY_HOPS)]
    return request.client.host if request.client else "unknown"


class RateLimiter:
    """Sliding-window limit: at most `limit` hits per `window` seconds per key.

    Memory is bounded: keys live in an LRU dict capped at `max_keys`, and idle keys are swept at most
    once a minute (O(keys) amortised, not per request)."""

    def __init__(self, limit: int, window: float = 3600.0, max_keys: int = 20_000):
        self.limit, self.window, self.max_keys = limit, window, max_keys
        self._hits: OrderedDict[str, deque] = OrderedDict()
        self._lock = threading.Lock()
        self._last_sweep = time.time()

    def check(self, key: str, what: str) -> None:
        if self.limit <= 0:
            return
        now = time.time()
        with self._lock:
            q = self._hits.get(key)
            if q is None:
                q = self._hits[key] = deque()
            self._hits.move_to_end(key)
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                retry = int(self.window - (now - q[0])) + 1
                raise HTTPException(
                    429,
                    f"Rate limit: max {self.limit} {what} per {int(self.window // 60)} min. Try again in {retry // 60 + 1} min.",
                    headers={"Retry-After": str(retry)},
                )
            q.append(now)
            while len(self._hits) > self.max_keys:
                self._hits.popitem(last=False)
            if now - self._last_sweep > 60:
                self._last_sweep = now
                for k in [k for k, v in self._hits.items() if not v or now - v[-1] > self.window]:
                    del self._hits[k]


class DailyBudget:
    """Counts expensive outbound calls per UTC day; once exhausted the app degrades (cached/offline data)."""

    def __init__(self, limit: int):
        self.limit = limit
        self._day = ""
        self._count = 0
        self._lock = threading.Lock()

    def take(self) -> bool:
        if self.limit <= 0:
            return True
        today = datetime.now(UTC).strftime("%Y-%m-%d")
        with self._lock:
            if today != self._day:
                self._day, self._count = today, 0
            if self._count >= self.limit:
                return False
            self._count += 1
            return True


def check_access_code(provided: str | None) -> None:
    expected = os.getenv("APP_ACCESS_CODE", "")
    if not expected:
        return  # open access (default)
    if not provided or not hmac.compare_digest(provided.encode(), expected.encode()):
        raise HTTPException(401, "Access code required")
