import httpx
import pytest

from apc.ingest.http import (
    DownloadBlockedError,
    HostRateLimiter,
    NotAPdfError,
    PoliteClient,
    TooLargeError,
    TransientHTTPError,
)

PDF = b"%PDF-1.7\n" + b"x" * 100
URL = "https://example-cement.com.pk/reports/ar-2026.pdf"
ROBOTS = "https://example-cement.com.pk/robots.txt"


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.now += s


def make_client(handler, *, max_attempts=3, max_bytes=10_000, clock=None):
    clock = clock or FakeClock()
    limiter = HostRateLimiter(3.0, clock=clock, sleep=clock.sleep)
    client = PoliteClient(
        "test-agent/1.0",
        transport=httpx.MockTransport(handler),
        limiter=limiter,
        max_attempts=max_attempts,
        max_bytes=max_bytes,
    )
    return client, clock


def router(routes: dict[str, list]):
    """Each URL maps to a list of responses served in order (last one repeats)."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append(url)
        queue = routes[url]
        resp = queue.pop(0) if len(queue) > 1 else queue[0]
        return resp

    handler.calls = calls
    return handler


def test_downloads_pdf_and_sends_user_agent():
    seen = {}

    def handler(request):
        seen["ua"] = request.headers["user-agent"]
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, content=PDF, headers={"content-type": "application/pdf"})

    client, _ = make_client(handler)
    got = client.download_pdf(URL)
    assert got.content == PDF
    assert seen["ua"] == "test-agent/1.0"


def test_robots_disallow_blocks_without_fetching_the_pdf():
    h = router({ROBOTS: [httpx.Response(200, text="User-agent: *\nDisallow: /reports/")]})
    client, _ = make_client(h)
    with pytest.raises(DownloadBlockedError, match="robots"):
        client.download_pdf(URL)
    assert URL not in h.calls


def test_robots_401_means_disallow_all():
    h = router({ROBOTS: [httpx.Response(401)]})
    client, _ = make_client(h)
    with pytest.raises(DownloadBlockedError):
        client.download_pdf(URL)


@pytest.mark.parametrize("status", [401, 403, 451])
def test_forbidden_is_blocked_and_not_retried(status):
    h = router({ROBOTS: [httpx.Response(404)], URL: [httpx.Response(status)]})
    client, _ = make_client(h)
    with pytest.raises(DownloadBlockedError, match=str(status)):
        client.download_pdf(URL)
    assert h.calls.count(URL) == 1


def test_transient_errors_are_retried_then_succeed(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)  # tenacity backoff
    h = router(
        {
            ROBOTS: [httpx.Response(404)],
            URL: [httpx.Response(503), httpx.Response(429), httpx.Response(200, content=PDF)],
        }
    )
    client, _ = make_client(h, max_attempts=3)
    assert client.download_pdf(URL).content == PDF
    assert h.calls.count(URL) == 3


def test_gives_up_after_max_attempts(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    h = router({ROBOTS: [httpx.Response(404)], URL: [httpx.Response(500)]})
    client, _ = make_client(h, max_attempts=2)
    with pytest.raises(TransientHTTPError):
        client.download_pdf(URL)
    assert h.calls.count(URL) == 2


def test_rejects_html_pretending_to_be_a_pdf():
    h = router(
        {ROBOTS: [httpx.Response(404)], URL: [httpx.Response(200, text="<html>login</html>")]}
    )
    client, _ = make_client(h)
    with pytest.raises(NotAPdfError):
        client.download_pdf(URL)


def test_rejects_oversized_download():
    big = b"%PDF-" + b"x" * 20_000
    h = router({ROBOTS: [httpx.Response(404)], URL: [httpx.Response(200, content=big)]})
    client, _ = make_client(h, max_bytes=10_000)
    with pytest.raises(TooLargeError):
        client.download_pdf(URL)


def test_rate_limiter_spaces_requests_to_the_same_host():
    h = router({ROBOTS: [httpx.Response(404)], URL: [httpx.Response(200, content=PDF)]})
    client, clock = make_client(h)
    client.download_pdf(URL)  # robots + pdf
    client.download_pdf(URL)  # pdf again (robots cached)
    # 3 requests to one host: the 2nd and 3rd each waited the full 3 s interval.
    assert clock.sleeps == [3.0, 3.0]
    assert h.calls.count(ROBOTS) == 1


def test_rate_limiter_is_per_host():
    clock = FakeClock()
    limiter = HostRateLimiter(3.0, clock=clock, sleep=clock.sleep)
    limiter.wait("a.com")
    limiter.wait("b.com")
    assert clock.sleeps == []
    clock.now += 1.0
    limiter.wait("a.com")
    assert clock.sleeps == [2.0]


def test_trickling_download_hits_the_deadline():
    from apc.ingest.http import DownloadTimeoutError

    clock = FakeClock()

    class Trickle(httpx.SyncByteStream):
        def __iter__(self):
            yield b"%PDF-"
            for _ in range(5):
                clock.now += 200  # each chunk arrives 200 s after the last
                yield b"x"

    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, stream=Trickle())

    limiter = HostRateLimiter(0.0, clock=clock, sleep=clock.sleep)
    client = PoliteClient(
        "t",
        transport=httpx.MockTransport(handler),
        limiter=limiter,
        deadline_seconds=600,
        clock=clock,
    )
    with pytest.raises(DownloadTimeoutError, match="600s"):
        client.download_pdf(URL)
