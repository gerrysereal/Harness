"""Short, bounded, per-process backoff for identical failed completion requests."""

import hashlib
import math
import time
from collections import OrderedDict
from collections.abc import Callable


class RetryGuard:
    def __init__(
        self, max_entries: int = 1024, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._max_entries = max(1, max_entries)
        self._clock = clock
        self._until: OrderedDict[str, float] = OrderedDict()

    def remaining(self, key: str) -> int:
        until = self._until.get(key)
        if until is None:
            return 0
        remaining = math.ceil(until - self._clock())
        if remaining <= 0:
            self._until.pop(key, None)
            return 0
        return remaining

    def mark(self, key: str, seconds: int) -> None:
        if seconds <= 0:
            return
        self._until[key] = self._clock() + min(seconds, 60)
        self._until.move_to_end(key)
        while len(self._until) > self._max_entries:
            self._until.popitem(last=False)

    def clear(self) -> None:
        self._until.clear()


def request_fingerprint(namespace: str, payload: str) -> str:
    # Only a digest and expiry are retained. No prompts, keys or bodies in the map.
    return hashlib.sha256((namespace + "\x00" + payload).encode("utf-8")).hexdigest()


api_retry_guard = RetryGuard()
