import asyncio
from collections import defaultdict, deque
from collections.abc import AsyncIterator


class _ModelBucket:
    def __init__(self) -> None:
        self.active: int = 0
        self.waiters: deque[QueueTicket] = deque()


class QueueTicket:
    def __init__(self, manager: "ModelQueueManager", model_id: str, limit: int) -> None:
        self._manager = manager
        self.model_id = model_id
        self.limit = max(1, limit)
        self.granted = False
        self.released = False
        self._changed = asyncio.Event()

    def _notify(self) -> None:
        self._changed.set()

    async def wait_positions(self) -> AsyncIterator[int]:
        if self.granted:
            yield 0
            return

        last_pos: int | None = None
        while not self.granted:
            pos = self._manager.position_of(self)
            if pos != last_pos:
                last_pos = pos
                yield pos
            self._changed.clear()
            if self.granted:
                break
            await self._changed.wait()
        yield 0

    def release(self) -> None:
        if self.released:
            return
        self.released = True
        self._manager.release_ticket(self)


class ModelQueueManager:
    def __init__(self) -> None:
        self._buckets: dict[str, _ModelBucket] = defaultdict(_ModelBucket)

    def enqueue(self, model_id: str, concurrency_limit: int) -> QueueTicket:
        limit = max(1, concurrency_limit)
        bucket = self._buckets[model_id]
        ticket = QueueTicket(self, model_id, limit)
        if bucket.active < limit and not bucket.waiters:
            bucket.active += 1
            ticket.granted = True
        else:
            bucket.waiters.append(ticket)
        return ticket

    def position_of(self, ticket: QueueTicket) -> int:
        if ticket.granted:
            return 0
        bucket = self._buckets[ticket.model_id]
        for idx, item in enumerate(bucket.waiters):
            if item is ticket:
                return idx + 1
        return 0

    def release_ticket(self, ticket: QueueTicket) -> None:
        bucket = self._buckets[ticket.model_id]
        if ticket.granted:
            bucket.active = max(0, bucket.active - 1)
            self._promote(bucket, ticket.limit)
        else:
            try:
                bucket.waiters.remove(ticket)
            except ValueError:
                return
            for waiter in bucket.waiters:
                waiter._notify()

    def _promote(self, bucket: _ModelBucket, fallback_limit: int) -> None:
        while bucket.waiters:
            head = bucket.waiters[0]
            limit = max(1, head.limit or fallback_limit)
            if bucket.active >= limit:
                break
            bucket.waiters.popleft()
            bucket.active += 1
            head.granted = True
            head._notify()
        for waiter in bucket.waiters:
            waiter._notify()

    def is_busy(self, model_id: str, concurrency_limit: int) -> bool:
        limit = max(1, concurrency_limit)
        bucket = self._buckets.get(model_id)
        if bucket is None:
            return False
        return bucket.active >= limit or bool(bucket.waiters)

    def reset(self) -> None:
        self._buckets.clear()


model_queue = ModelQueueManager()
