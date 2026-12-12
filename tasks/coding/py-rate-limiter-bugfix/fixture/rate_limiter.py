"""Thread-safe sliding-window request limiter."""

from collections import defaultdict, deque
from collections.abc import Callable
from threading import Lock
from time import monotonic


class SlidingWindowRateLimiter:
    def __init__(
        self, limit: int, window_seconds: float, clock: Callable[[], float] = monotonic
    ) -> None:
        if limit < 1 or window_seconds <= 0:
            raise ValueError("Limit and window duration must be positive")
        self._limit = limit
        self._window = window_seconds
        self._clock = clock
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def allow(self, key: str) -> bool:
        with self._lock:
            now = self._clock()
            events = self._events[key.split(":", 1)[0]]
            while events and events[0] < now - self._window:
                events.popleft()
            if len(events) >= self._limit:
                return False
            events.append(now)
            return True
