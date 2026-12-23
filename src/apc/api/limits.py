"""Request guards: input normalisation and a per-client token-bucket rate limit."""

from __future__ import annotations

import hashlib
import re
import threading
import time
import unicodedata

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")


class QuestionRejected(ValueError):
    pass


def normalise_question(raw: str, max_chars: int) -> str:
    """NFKC, strip control and bidi-override characters, collapse whitespace, enforce length."""
    q = unicodedata.normalize("NFKC", raw or "")
    q = _CONTROL.sub(" ", q)
    q = re.sub(r"\s+", " ", q).strip()
    if not q:
        raise QuestionRejected("empty question")
    if len(q) > max_chars:
        raise QuestionRejected(f"question longer than {max_chars} characters")
    return q


def client_ip(peer: str | None, forwarded_for: str | None, trusted: list[str]) -> str:
    """The address to rate-limit. Only when the direct peer is a trusted proxy is
    X-Forwarded-For read, and then the right-most address that is not itself a trusted proxy
    (addresses to its left were supplied by the client and could be anything)."""
    peer = peer or "unknown"
    if peer not in trusted or not forwarded_for:
        return peer
    hops = [h.strip() for h in forwarded_for.split(",") if h.strip()]
    for hop in reversed(hops):
        if hop not in trusted:
            return hop
    return peer


def client_hash(ip: str, salt: str) -> str:
    """Store a salted hash, never the raw IP address."""
    return hashlib.sha256(f"{salt}:{ip}".encode()).hexdigest()[:16]


class RateLimiter:
    """Token bucket per client: `burst` requests at once, refilled at `per_minute`."""

    def __init__(self, per_minute: float, burst: int, clock=time.monotonic, max_clients=10_000):
        self.rate = per_minute / 60.0
        self.burst = float(burst)
        self.clock = clock
        self.max_clients = max_clients
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def check(self, key: str) -> float:
        """0 if allowed (and a token is taken), else seconds until the next token."""
        now = self.clock()
        with self._lock:
            tokens, last = self._buckets.get(key, (self.burst, now))
            tokens = min(self.burst, tokens + (now - last) * self.rate)
            if tokens >= 1:
                self._buckets[key] = (tokens - 1, now)
                if len(self._buckets) > self.max_clients:  # forget the idlest clients
                    for k in sorted(self._buckets, key=lambda k: self._buckets[k][1])[:1000]:
                        del self._buckets[k]
                return 0.0
            self._buckets[key] = (tokens, now)
            return (1 - tokens) / self.rate
