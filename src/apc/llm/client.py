"""A small, provider-agnostic LLM client with schema-validated JSON output and a spend cap.

One adapter covers every OpenAI-compatible `/chat/completions` endpoint: local Ollama (the
default, $0), OpenAI, and hosted gateways that speak the same protocol. Which one is used is
configuration, not code.

Guarantees:
- Output is parsed and validated against a Pydantic model. Invalid output gets one retry
  with the validation error; after that the call fails (`LLMOutputInvalid`). Callers never
  see unvalidated text.
- Before each call, today's spend plus the worst-case cost of this call must fit under the
  daily cap, or the call is refused (`SpendCapExceeded`) without contacting the provider.
- Every call, including failures and refusals, is written to the ledger.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from apc.config import Settings

T = TypeVar("T", bound=BaseModel)
CHARS_PER_TOKEN = 3  # conservative estimate for the pre-call cost check
_THINK = re.compile(r"<think>.*?</think>", re.S)


class LLMError(Exception):
    pass


class SpendCapExceeded(LLMError):
    pass


class LLMOutputInvalid(LLMError):
    pass


class LLMUnavailable(LLMError):
    pass


@dataclass(frozen=True)
class CallRecord:
    purpose: str
    provider: str
    model: str
    tokens_in: int
    tokens_out: int
    cost_usd: Decimal
    latency_ms: int
    status: str
    error: str | None = None
    document_id: str | None = None


class Ledger(Protocol):
    def spent_today(self) -> Decimal: ...

    def record(self, call: CallRecord) -> None: ...


class MemoryLedger:
    def __init__(self) -> None:
        self.calls: list[CallRecord] = []

    def spent_today(self) -> Decimal:
        return sum((c.cost_usd for c in self.calls), Decimal(0))

    def record(self, call: CallRecord) -> None:
        self.calls.append(call)


class PostgresLedger:
    """Ledger in ops.llm_call. Uses its own autocommit connection so a record survives the
    caller's transaction being rolled back."""

    def __init__(self, conninfo: str) -> None:
        import psycopg

        self._conn = psycopg.connect(conninfo, autocommit=True)

    def spent_today(self) -> Decimal:
        row = self._conn.execute(
            "SELECT coalesce(sum(cost_usd), 0) FROM ops.llm_call "
            "WHERE created_at >= date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"
        ).fetchone()
        return Decimal(row[0])

    def record(self, call: CallRecord) -> None:
        self._conn.execute(
            """INSERT INTO ops.llm_call (purpose, provider, model, tokens_in, tokens_out,
                   cost_usd, latency_ms, status, error, document_id)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (
                call.purpose,
                call.provider,
                call.model,
                call.tokens_in,
                call.tokens_out,
                call.cost_usd,
                call.latency_ms,
                call.status,
                call.error,
                call.document_id,
            ),
        )

    def close(self) -> None:
        self._conn.close()


class LLMClient(Protocol):
    model: str

    def complete_json(
        self,
        *,
        system: str,
        user: str,
        schema: type[T],
        purpose: str,
        document_id: str | None = None,
    ) -> T: ...


class OpenAICompatibleClient:
    provider = "openai_compatible"

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        ledger: Ledger,
        api_key: str = "",
        timeout_seconds: float = 120.0,
        max_output_tokens: int = 600,
        price_in_per_mtok: float = 0.0,
        price_out_per_mtok: float = 0.0,
        daily_cap_usd: float = 0.5,
        reasoning_effort: str | None = "none",
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.model = model
        self.ledger = ledger
        self.max_output_tokens = max_output_tokens
        self.price_in = Decimal(str(price_in_per_mtok))
        self.price_out = Decimal(str(price_out_per_mtok))
        self.cap = Decimal(str(daily_cap_usd))
        self.reasoning_effort = reasoning_effort
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers=headers,
            timeout=timeout_seconds,
            transport=transport,
        )

    @classmethod
    def from_settings(cls, s: Settings, ledger: Ledger) -> OpenAICompatibleClient:
        return cls(
            base_url=s.llm_base_url,
            model=s.llm_model,
            ledger=ledger,
            api_key=s.llm_api_key.get_secret_value(),
            timeout_seconds=s.llm_timeout_seconds,
            max_output_tokens=s.llm_max_output_tokens,
            price_in_per_mtok=s.llm_price_in_per_mtok,
            price_out_per_mtok=s.llm_price_out_per_mtok,
            daily_cap_usd=s.daily_spend_cap_usd,
        )

    def close(self) -> None:
        self._http.close()

    def cost(self, tokens_in: int, tokens_out: int) -> Decimal:
        return (tokens_in * self.price_in + tokens_out * self.price_out) / Decimal(1_000_000)

    def _record(
        self,
        purpose: str,
        status: str,
        *,
        tin: int = 0,
        tout: int = 0,
        ms: int = 0,
        error: str | None = None,
        document_id: str | None = None,
    ) -> None:
        self.ledger.record(
            CallRecord(
                purpose,
                self.provider,
                self.model,
                tin,
                tout,
                self.cost(tin, tout),
                ms,
                status,
                error,
                document_id,
            )
        )

    def complete_json(
        self,
        *,
        system: str,
        user: str,
        schema: type[T],
        purpose: str,
        document_id: str | None = None,
    ) -> T:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        last_error = ""
        for _attempt in range(2):
            worst = self.cost(
                sum(len(m["content"]) for m in messages) // CHARS_PER_TOKEN + 1,
                self.max_output_tokens,
            )
            if self.ledger.spent_today() + worst > self.cap:
                self._record(
                    purpose, "refused_cap", document_id=document_id, error=f"cap {self.cap} USD/day"
                )
                raise SpendCapExceeded(f"daily LLM spend cap of {self.cap} USD reached")
            body: dict = {
                "model": self.model,
                "messages": messages,
                "temperature": 0,
                "seed": 0,
                "max_tokens": self.max_output_tokens,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": schema.__name__,
                        "schema": schema.model_json_schema(),
                        "strict": True,
                    },
                },
            }
            if self.reasoning_effort:
                body["reasoning_effort"] = self.reasoning_effort
            start = time.monotonic()
            try:
                resp = self._http.post("/chat/completions", json=body)
                resp.raise_for_status()
                data = resp.json()
            except (httpx.HTTPError, ValueError) as e:
                ms = int((time.monotonic() - start) * 1000)
                self._record(purpose, "error", ms=ms, error=str(e)[:500], document_id=document_id)
                raise LLMUnavailable(f"{self.provider} call failed: {e}") from e
            ms = int((time.monotonic() - start) * 1000)
            usage = data.get("usage") or {}
            tin, tout = int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))
            content = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
            content = _THINK.sub("", content).strip()
            try:
                parsed = schema.model_validate(json.loads(content))
            except (json.JSONDecodeError, ValidationError) as e:
                last_error = str(e)[:800]
                self._record(
                    purpose,
                    "invalid_output",
                    tin=tin,
                    tout=tout,
                    ms=ms,
                    error=last_error,
                    document_id=document_id,
                )
                messages = [
                    *messages,
                    {"role": "assistant", "content": content[:2000]},
                    {
                        "role": "user",
                        "content": "That output was invalid: "
                        f"{last_error}\nReply again with JSON matching the schema only.",
                    },
                ]
                continue
            self._record(purpose, "ok", tin=tin, tout=tout, ms=ms, document_id=document_id)
            return parsed
        raise LLMOutputInvalid(f"output failed schema validation twice: {last_error}")
