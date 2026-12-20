import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request, status

from app.config import get_settings


class SlidingWindowLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, limit: int, window_sec: int) -> None:
        now = time.monotonic()
        cutoff = now - window_sec
        bucket = self._hits[key]
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests. Please try again later.",
            )
        bucket.append(now)

    def reset(self) -> None:
        self._hits.clear()


auth_limiter = SlidingWindowLimiter()


def enforce_auth_rate_limit(request: Request, action: str) -> None:
    settings = get_settings()
    client_host = request.client.host if request.client else "unknown"
    auth_limiter.check(
        key=f"{action}:{client_host}",
        limit=settings.auth_rate_limit_max,
        window_sec=settings.auth_rate_limit_window_sec,
    )
