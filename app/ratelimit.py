"""In-memory sliding-window rate limiter.

Good for a single process. Behind several workers or replicas, swap the storage for Redis
(the interface is one method: ``hit``).
"""

import math
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import HTTPException, Response, status


@dataclass(frozen=True)
class RateResult:
    allowed: bool
    limit: int
    remaining: int
    reset_after: float


class SlidingWindowLimiter:
    def __init__(
        self, limit: int, window_seconds: float = 60.0, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.limit = limit
        self.window = window_seconds
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        self._calls = 0

    def hit(self, key: str) -> RateResult:
        now = self._clock()
        with self._lock:
            self._calls += 1
            if self._calls % 1000 == 0:
                self._prune(now)
            bucket = self._hits.setdefault(key, deque())
            cutoff = now - self.window
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.limit:
                reset = bucket[0] + self.window - now
                return RateResult(False, self.limit, 0, reset)
            bucket.append(now)
            reset = bucket[0] + self.window - now
            return RateResult(True, self.limit, self.limit - len(bucket), reset)

    def _prune(self, now: float) -> None:
        cutoff = now - self.window
        stale = [k for k, b in self._hits.items() if not b or b[-1] <= cutoff]
        for k in stale:
            del self._hits[k]

    def __len__(self) -> int:
        return len(self._hits)


def rate_headers(result: RateResult) -> dict[str, str]:
    return {
        "X-RateLimit-Limit": str(result.limit),
        "X-RateLimit-Remaining": str(result.remaining),
        "X-RateLimit-Reset": str(math.ceil(result.reset_after)),
    }


def enforce(limiter: SlidingWindowLimiter, key: str, response: Response | None = None) -> None:
    """Count one request for ``key``; raise 429 when over the limit."""
    result = limiter.hit(key)
    headers = rate_headers(result)
    if not result.allowed:
        headers["Retry-After"] = str(max(1, math.ceil(result.reset_after)))
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Rate limit exceeded.", headers=headers)
    if response is not None:
        response.headers.update(headers)
