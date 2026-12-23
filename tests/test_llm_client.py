import json
from decimal import Decimal

import httpx
import pytest
from pydantic import BaseModel

from apc.llm.client import (
    LLMOutputInvalid,
    LLMUnavailable,
    MemoryLedger,
    OpenAICompatibleClient,
    SpendCapExceeded,
)


class Pick(BaseModel):
    row_id: int
    raw_text: str


def reply(content, tin=100, tout=20, status=200):
    return httpx.Response(
        status,
        json={
            "choices": [{"message": {"role": "assistant", "content": content}}],
            "usage": {"prompt_tokens": tin, "completion_tokens": tout},
        },
    )


def client(responses, ledger=None, **kw):
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        r = responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    c = OpenAICompatibleClient(
        base_url="http://llm.test/v1",
        model="m",
        ledger=ledger or MemoryLedger(),
        transport=httpx.MockTransport(handler),
        **kw,
    )
    return c, seen


def call(c):
    return c.complete_json(system="s", user="u", schema=Pick, purpose="test")


def test_valid_output_is_parsed_and_recorded():
    ledger = MemoryLedger()
    c, seen = client(
        [reply('{"row_id": 3, "raw_text": "1,234"}')],
        ledger,
        price_in_per_mtok=1.0,
        price_out_per_mtok=2.0,
    )
    assert call(c) == Pick(row_id=3, raw_text="1,234")
    body = seen[0]
    assert body["response_format"]["type"] == "json_schema"
    assert body["temperature"] == 0 and body["reasoning_effort"] == "none"
    [rec] = ledger.calls
    assert (rec.status, rec.tokens_in, rec.tokens_out) == ("ok", 100, 20)
    assert rec.cost_usd == Decimal("0.00014")


def test_thinking_block_is_stripped():
    c, _ = client([reply('<think>hmm</think>\n{"row_id": 1, "raw_text": "-"}')])
    assert call(c).row_id == 1


def test_invalid_output_retried_once_then_fails():
    ledger = MemoryLedger()
    c, seen = client([reply("not json"), reply('{"row_id": "x"}')], ledger)
    with pytest.raises(LLMOutputInvalid):
        call(c)
    assert [r.status for r in ledger.calls] == ["invalid_output", "invalid_output"]
    assert "invalid" in seen[1]["messages"][-1]["content"]


def test_retry_can_recover():
    c, _ = client([reply("{}"), reply('{"row_id": 2, "raw_text": "5"}')])
    assert call(c).row_id == 2


def test_spend_cap_refuses_before_calling_provider():
    ledger = MemoryLedger()
    c, seen = client(
        [],
        ledger,
        price_in_per_mtok=1000.0,
        price_out_per_mtok=1000.0,
        daily_cap_usd=0.01,
        max_output_tokens=600,
    )
    with pytest.raises(SpendCapExceeded):
        call(c)
    assert seen == []
    assert [r.status for r in ledger.calls] == ["refused_cap"]


def test_local_model_at_zero_price_is_never_capped():
    c, _ = client([reply('{"row_id": 1, "raw_text": "1"}')], daily_cap_usd=0.0)
    assert call(c).row_id == 1


def test_provider_errors_are_recorded():
    ledger = MemoryLedger()
    c, _ = client([httpx.ConnectError("refused")], ledger)
    with pytest.raises(LLMUnavailable):
        call(c)
    c2, _ = client([reply("", status=500)], ledger)
    with pytest.raises(LLMUnavailable):
        call(c2)
    assert [r.status for r in ledger.calls] == ["error", "error"]
