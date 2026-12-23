import time

import pytest
from fastapi.testclient import TestClient

from apc.api.app import create_app
from apc.api.limits import QuestionRejected, RateLimiter, normalise_question
from apc.config import Settings
from apc.qa.compose import Answer


class FakeService:
    def __init__(self, delay=0.0):
        self.asked, self.delay = [], delay

    def ask(self, question, client=None):
        self.asked.append((question, client))
        time.sleep(self.delay)
        return Answer(route="numeric", status="answered", text=f"echo: {question}")

    def companies(self):
        return [{"ticker": "KOHC", "legal_name": "Kohat Cement Company Limited", "years": [2026]}]

    def health(self):
        return {"documents": {"current": 1}}

    def document(self, document_id):
        return None


def client(svc=None, **settings):
    s = Settings(**{"api_rate_per_minute": 60, "api_rate_burst": 3, **settings})
    return TestClient(create_app(s, svc or FakeService()))


def test_normalise_strips_controls_bidi_and_whitespace():
    assert normalise_question("  Lucky\u202e  revenue\x00 2026 ", 100) == "Lucky revenue 2026"
    assert normalise_question("\uff2c\uff35\uff23\uff2b", 100) == "LUCK"  # NFKC full-width
    with pytest.raises(QuestionRejected):
        normalise_question(" \n\t ", 100)
    with pytest.raises(QuestionRejected):
        normalise_question("x" * 101, 100)
    assert normalise_question("a" + " " * 500 + "b", 10) == "a b"  # padding doesn't count


def test_rate_limiter_bursts_then_refills():
    now = [0.0]
    rl = RateLimiter(per_minute=60, burst=2, clock=lambda: now[0])
    assert rl.check("a") == 0 and rl.check("a") == 0
    assert rl.check("a") == pytest.approx(1.0)
    assert rl.check("b") == 0  # separate bucket per client
    now[0] = 1.0
    assert rl.check("a") == 0


def test_ask_returns_answer_and_hashes_the_client():
    svc = FakeService()
    with client(svc) as c:
        r = c.post("/api/ask", json={"question": "  Kohat cash 2026 "})
    assert r.status_code == 200
    body = r.json()
    assert body["text"] == "echo: Kohat cash 2026" and body["latency_ms"] >= 0
    _, who = svc.asked[0]
    assert len(who) == 16 and "testclient" not in who  # salted hash, not the address
    assert r.headers["x-content-type-options"] == "nosniff"


def test_ask_validates_length_and_rate():
    with client(api_max_question_chars=20) as c:
        assert c.post("/api/ask", json={"question": "x" * 21}).status_code == 422
        assert c.post("/api/ask", json={"question": ""}).status_code == 422
        assert c.post("/api/ask", json={}).status_code == 422
    with client(api_rate_burst=2) as c:
        codes = [c.post("/api/ask", json={"question": "q"}).status_code for _ in range(3)]
        assert codes == [200, 200, 429]


def test_ask_times_out():
    with client(FakeService(delay=1.0), api_request_timeout_seconds=0.1) as c:
        r = c.post("/api/ask", json={"question": "slow"})
    assert r.status_code == 504


def test_read_endpoints_and_document_ids():
    with client() as c:
        assert c.get("/api/companies").json()[0]["ticker"] == "KOHC"
        assert c.get("/api/health").json() == {"documents": {"current": 1}}
        assert c.get("/api/healthz").json() == {"status": "ok"}
        assert c.get("/api/documents/not-a-uuid/pdf").status_code == 404
        assert c.get("/api/documents/../../etc/passwd/pdf").status_code == 404
        unknown = "00000000-0000-0000-0000-000000000000"
        assert c.get(f"/api/documents/{unknown}/pdf").status_code == 404


def test_evaluation_summary_reads_only_rates(tmp_path):
    import json as _json

    from apc.api.service import evaluation_summary

    assert evaluation_summary("dev", tmp_path) is None
    report = {
        "run_at": "t",
        "git_sha": "abc",
        "gold": {"labelled": 0, "target_facts": 90},
        "facts": {
            "coverage": {"value": 0.5, "hits": 45, "total": 90},
            "errors": [{"ticker": "KOHC"}],
        },
        "answers": {
            "questions": 28,
            "route_accuracy": {"value": 1.0, "hits": 28, "total": 28},
            "by_question": [{"id": "Q01"}],
        },
    }
    (tmp_path / "baseline-dev.json").write_text(_json.dumps(report))
    s = evaluation_summary("dev", tmp_path)
    assert s["coverage"] == {"value": 0.5, "hits": 45, "total": 90}
    assert s["answer_accuracy"] == {"value": None, "hits": None, "total": None}
    assert "errors" not in s and "by_question" not in s


def test_forwarded_for_only_believed_from_trusted_proxies():
    from apc.api.limits import client_ip

    proxy = ["10.0.0.5"]
    assert client_ip("203.0.113.9", "1.2.3.4", proxy) == "203.0.113.9"  # untrusted peer
    assert client_ip("10.0.0.5", "198.51.100.7", proxy) == "198.51.100.7"
    # a client-supplied hop on the left can't choose the bucket
    assert client_ip("10.0.0.5", "6.6.6.6, 198.51.100.7", proxy) == "198.51.100.7"
    assert client_ip("10.0.0.5", None, proxy) == "10.0.0.5"
    assert client_ip(None, "1.2.3.4", []) == "unknown"
