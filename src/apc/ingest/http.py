"""A polite HTTP client for downloading official PDFs.

Etiquette rules (see README, "Data sources and rules"):
- identify ourselves with a descriptive User-Agent;
- obey robots.txt (a missing robots.txt means "allowed");
- at most one request per host every `min_interval` seconds;
- retry only transient failures (timeouts, 429, 5xx) with exponential backoff, honouring
  Retry-After;
- treat 401/403 and robots refusals as *blocked*: stop and ask a human for the file instead of
  trying to get around the block.
"""

from __future__ import annotations

import ssl
import time
import urllib.robotparser
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx
import truststore
from tenacity import (
    RetryCallState,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

PDF_MAGIC = b"%PDF-"


class DownloadBlockedError(RuntimeError):
    """The server or robots.txt refused us. Do not retry; ask a human for the file."""


class TransientHTTPError(RuntimeError):
    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class NotAPdfError(ValueError):
    pass


class DownloadTimeoutError(RuntimeError):
    """The whole download took longer than the deadline (e.g. a server trickling bytes).
    Not retried: a slow server is not helped by asking again immediately."""


class TooLargeError(ValueError):
    pass


@dataclass(frozen=True)
class Downloaded:
    url: str
    final_url: str
    content: bytes
    content_type: str


class HostRateLimiter:
    """Per-host minimum interval between requests."""

    def __init__(
        self,
        min_interval: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.min_interval = min_interval
        self._clock = clock
        self._sleep = sleep
        self._last: dict[str, float] = {}

    def wait(self, host: str) -> None:
        last = self._last.get(host)
        if last is not None:
            remaining = self.min_interval - (self._clock() - last)
            if remaining > 0:
                self._sleep(remaining)
        self._last[host] = self._clock()


def _wait_with_retry_after(state: RetryCallState) -> float:
    exc = state.outcome.exception() if state.outcome else None
    backoff = wait_exponential(multiplier=2, min=2, max=60)(state)
    if isinstance(exc, TransientHTTPError) and exc.retry_after:
        return max(backoff, min(exc.retry_after, 300.0))
    return backoff


class PoliteClient:
    def __init__(
        self,
        user_agent: str,
        *,
        min_interval: float = 3.0,
        timeout: float = 60.0,
        max_attempts: int = 4,
        max_bytes: int = 150 * 1024 * 1024,
        deadline_seconds: float = 600.0,
        transport: httpx.BaseTransport | None = None,
        limiter: HostRateLimiter | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.user_agent = user_agent
        self.max_bytes = max_bytes
        self.deadline_seconds = deadline_seconds
        self._clock = clock
        self.max_attempts = max_attempts
        self.limiter = limiter or HostRateLimiter(min_interval)
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._client = httpx.Client(
            headers={"User-Agent": user_agent, "Accept": "application/pdf,*/*;q=0.5"},
            timeout=timeout,
            follow_redirects=True,
            transport=transport,
            # Verify TLS with the operating system's trust store (some company sites only
            # validate there); verification is never disabled.
            verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT),
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> PoliteClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # --- robots.txt -------------------------------------------------------------------------
    def allowed_by_robots(self, url: str) -> bool:
        p = urlparse(url)
        origin = f"{p.scheme}://{p.netloc}"
        if origin not in self._robots:
            self._robots[origin] = self._fetch_robots(origin)
        parser = self._robots[origin]
        return True if parser is None else parser.can_fetch(self.user_agent, url)

    def _fetch_robots(self, origin: str) -> urllib.robotparser.RobotFileParser | None:
        self.limiter.wait(urlparse(origin).netloc)
        try:
            r = self._client.get(f"{origin}/robots.txt")
        except httpx.HTTPError:
            return None  # unreachable robots.txt: treat as no rules (the GET will fail loudly)
        if r.status_code in (401, 403):
            # Per RFC 9309 an unauthorized robots.txt means "disallow all".
            parser = urllib.robotparser.RobotFileParser()
            parser.parse(["User-agent: *", "Disallow: /"])
            return parser
        if r.status_code >= 400:
            return None  # 404 etc.: no rules
        parser = urllib.robotparser.RobotFileParser()
        parser.parse(r.text.splitlines())
        return parser

    # --- download ---------------------------------------------------------------------------
    def download_pdf(self, url: str) -> Downloaded:
        if not self.allowed_by_robots(url):
            raise DownloadBlockedError(f"robots.txt disallows {url}")

        @retry(
            retry=retry_if_exception_type((TransientHTTPError, httpx.TransportError)),
            stop=stop_after_attempt(self.max_attempts),
            wait=_wait_with_retry_after,
            reraise=True,
        )
        def _attempt() -> Downloaded:
            return self._get_once(url)

        return _attempt()

    def _get_once(self, url: str) -> Downloaded:
        self.limiter.wait(urlparse(url).netloc)
        with self._client.stream("GET", url) as r:
            if r.status_code in (401, 403, 451):
                raise DownloadBlockedError(f"HTTP {r.status_code} for {url}")
            if r.status_code == 429 or r.status_code >= 500:
                raise TransientHTTPError(
                    f"HTTP {r.status_code} for {url}", _parse_retry_after(r.headers)
                )
            if r.status_code != 200:
                raise httpx.HTTPStatusError(
                    f"HTTP {r.status_code} for {url}", request=r.request, response=r
                )
            declared = int(r.headers.get("content-length") or 0)
            if declared > self.max_bytes:
                raise TooLargeError(f"{url} is {declared} bytes (limit {self.max_bytes})")
            chunks, total = [], 0
            started = self._clock()
            for chunk in r.iter_bytes():
                if self._clock() - started > self.deadline_seconds:
                    raise DownloadTimeoutError(
                        f"{url}: only {total} bytes after {self.deadline_seconds:.0f}s"
                    )
                total += len(chunk)
                if total > self.max_bytes:
                    raise TooLargeError(f"{url} exceeded {self.max_bytes} bytes")
                chunks.append(chunk)
            content = b"".join(chunks)
            if not content.startswith(PDF_MAGIC):
                raise NotAPdfError(
                    f"{url} did not return a PDF (content-type {r.headers.get('content-type')!r})"
                )
            return Downloaded(
                url=url,
                final_url=str(r.url),
                content=content,
                content_type=r.headers.get("content-type", "application/pdf"),
            )


def _parse_retry_after(headers: httpx.Headers) -> float | None:
    value = headers.get("retry-after")
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None  # HTTP-date form: fall back to exponential backoff
