"""Small, dependency-free infrastructure pieces: rate limiter, TTL cache,
conversation memory, metrics and JSON logging.

All are in-process. Running several replicas? Back RateLimiter/TTLCache with
Redis behind the same method signatures."""
from __future__ import annotations

import json
import logging
import threading
import time
from collections import OrderedDict, deque


# ---------------------------------------------------------------- rate limit
class RateLimiter:
    """Token bucket per key. limit_per_min=0 disables limiting."""

    def __init__(self, limit_per_min: int, clock=time.monotonic):
        self.capacity = float(limit_per_min)
        self.rate = limit_per_min / 60.0
        self.clock = clock
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> tuple[bool, float]:
        """Returns (allowed, retry_after_seconds)."""
        if self.capacity <= 0:
            return True, 0.0
        now = self.clock()
        with self._lock:
            tokens, last = self._buckets.get(key, (self.capacity, now))
            tokens = min(self.capacity, tokens + (now - last) * self.rate)
            if tokens >= 1:
                self._buckets[key] = (tokens - 1, now)
                allowed, retry = True, 0.0
            else:
                self._buckets[key] = (tokens, now)
                allowed, retry = False, (1 - tokens) / self.rate
            if len(self._buckets) > 10000:  # drop idle buckets
                cutoff = now - 120
                self._buckets = {k: v for k, v in self._buckets.items() if v[1] > cutoff}
        return allowed, retry


# --------------------------------------------------------------------- cache
class TTLCache:
    def __init__(self, ttl_s: int, max_size: int, clock=time.monotonic):
        self.ttl, self.max, self.clock = ttl_s, max_size, clock
        self._d: OrderedDict = OrderedDict()
        self._lock = threading.Lock()
        self.hits = self.misses = 0

    def get(self, key):
        if self.ttl <= 0:
            return None
        with self._lock:
            item = self._d.get(key)
            if item and item[0] > self.clock():
                self._d.move_to_end(key)
                self.hits += 1
                return item[1]
            self._d.pop(key, None)
            self.misses += 1
            return None

    def set(self, key, value) -> None:
        if self.ttl <= 0:
            return
        with self._lock:
            self._d[key] = (self.clock() + self.ttl, value)
            self._d.move_to_end(key)
            while len(self._d) > self.max:
                self._d.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._d.clear()


# ------------------------------------------------------- conversation memory
class ConversationMemory:
    """Last N (question, query) turns per (user, session) so follow-ups work."""

    def __init__(self, max_turns: int, ttl_s: int, clock=time.monotonic):
        self.max_turns, self.ttl, self.clock = max_turns, ttl_s, clock
        self._s: dict[tuple, tuple[float, deque]] = {}
        self._lock = threading.Lock()

    def messages(self, user: str, session_id: str | None) -> list[dict]:
        if not session_id or self.max_turns <= 0:
            return []
        with self._lock:
            entry = self._s.get((user, session_id))
            if not entry or entry[0] < self.clock():
                return []
            msgs: list[dict] = []
            for q, query in entry[1]:
                msgs += [{"role": "user", "content": q}, {"role": "assistant", "content": f"```sql\n{query}\n```"}]
            return msgs

    def add(self, user: str, session_id: str | None, question: str, query: str) -> None:
        if not session_id or self.max_turns <= 0:
            return
        with self._lock:
            now = self.clock()
            for k in [k for k, v in self._s.items() if v[0] < now]:  # purge expired
                del self._s[k]
            _, turns = self._s.get((user, session_id), (0, deque(maxlen=self.max_turns)))
            turns.append((question, query))
            self._s[(user, session_id)] = (now + self.ttl, turns)


# ------------------------------------------------------------------- metrics
_BUCKETS = (0.01, 0.05, 0.1, 0.5, 1, 2.5, 5, 10, float("inf"))


class Metrics:
    """Prometheus text-format counters and one latency histogram."""

    def __init__(self):
        self._c: dict[tuple, float] = {}
        self._h = [0] * len(_BUCKETS)
        self._sum = 0.0
        self._n = 0
        self._lock = threading.Lock()

    def inc(self, name: str, **labels) -> None:
        key = (name, tuple(sorted(labels.items())))
        with self._lock:
            self._c[key] = self._c.get(key, 0) + 1

    def observe(self, seconds: float) -> None:
        with self._lock:
            for i, b in enumerate(_BUCKETS):
                if seconds <= b:
                    self._h[i] += 1
            self._sum += seconds
            self._n += 1

    def render(self) -> str:
        lines = []
        with self._lock:
            for (name, labels), v in sorted(self._c.items()):
                lab = ",".join(f'{k}="{val}"' for k, val in labels)
                lines.append(f"{name}{{{lab}}} {v:g}" if lab else f"{name} {v:g}")
            lines.append("# TYPE askql_ask_seconds histogram")
            for b, c in zip(_BUCKETS, self._h):
                le = "+Inf" if b == float("inf") else f"{b:g}"
                lines.append(f'askql_ask_seconds_bucket{{le="{le}"}} {c}')
            lines += [f"askql_ask_seconds_sum {self._sum:.6f}", f"askql_ask_seconds_count {self._n}"]
        return "\n".join(lines) + "\n"


# ------------------------------------------------------------------- logging
class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        out.update(getattr(record, "extra_fields", {}))
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, default=str)


def setup_logging(level: str = "INFO") -> logging.Logger:
    logger = logging.getLogger("askql")
    logger.setLevel(level)
    if not logger.handlers:
        h = logging.StreamHandler()
        h.setFormatter(JsonFormatter())
        logger.addHandler(h)
        logger.propagate = False
    return logger


def log(logger: logging.Logger, msg: str, level: int = logging.INFO, **fields) -> None:
    logger.log(level, msg, extra={"extra_fields": fields})
