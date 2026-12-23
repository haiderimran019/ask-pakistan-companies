"""Embeddings through any OpenAI-compatible `/embeddings` endpoint (local Ollama by default).
Shares the LLM ledger and daily spend cap: every call is recorded with purpose 'embed'."""

from __future__ import annotations

import time
from decimal import Decimal

import httpx

from apc.config import Settings
from apc.llm.client import CHARS_PER_TOKEN, CallRecord, Ledger, LLMUnavailable, SpendCapExceeded


class EmbeddingClient:
    provider = "openai_compatible"

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        dim: int,
        ledger: Ledger,
        api_key: str = "",
        price_per_mtok: float = 0.0,
        daily_cap_usd: float = 0.5,
        doc_prefix: str = "",
        query_prefix: str = "",
        timeout_seconds: float = 60.0,
        batch_size: int = 32,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.model, self.dim, self.ledger = model, dim, ledger
        self.price = Decimal(str(price_per_mtok))
        self.cap = Decimal(str(daily_cap_usd))
        self.doc_prefix, self.query_prefix = doc_prefix, query_prefix
        self.batch_size = batch_size
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers=headers,
            timeout=timeout_seconds,
            transport=transport,
        )

    @classmethod
    def from_settings(cls, s: Settings, ledger: Ledger) -> EmbeddingClient:
        return cls(
            base_url=s.embedding_base_url,
            model=s.embedding_model,
            dim=s.embedding_dim,
            ledger=ledger,
            api_key=s.embedding_api_key.get_secret_value(),
            price_per_mtok=s.embedding_price_per_mtok,
            daily_cap_usd=s.daily_spend_cap_usd,
            doc_prefix=s.embedding_doc_prefix,
            query_prefix=s.embedding_query_prefix,
            timeout_seconds=s.embedding_timeout_seconds,
        )

    def close(self) -> None:
        self._http.close()

    def cost(self, tokens: int) -> Decimal:
        return tokens * self.price / Decimal(1_000_000)

    def embed_documents(
        self, texts: list[str], document_id: str | None = None
    ) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            batch = [self.doc_prefix + t for t in texts[i : i + self.batch_size]]
            out.extend(self._embed(batch, "embed", document_id))
        return out

    def embed_query(self, text: str) -> list[float]:
        return self._embed([self.query_prefix + text], "embed_query", None)[0]

    def _record(self, purpose, status, tokens=0, ms=0, error=None, document_id=None):
        self.ledger.record(
            CallRecord(
                purpose,
                self.provider,
                self.model,
                tokens,
                0,
                self.cost(tokens),
                ms,
                status,
                error,
                document_id,
            )
        )

    def _embed(self, inputs: list[str], purpose: str, document_id: str | None):
        estimate = sum(len(t) for t in inputs) // CHARS_PER_TOKEN + 1
        if self.ledger.spent_today() + self.cost(estimate) > self.cap:
            self._record(
                purpose, "refused_cap", error=f"cap {self.cap} USD/day", document_id=document_id
            )
            raise SpendCapExceeded(f"daily spend cap of {self.cap} USD reached")
        start = time.monotonic()
        try:
            resp = self._http.post("/embeddings", json={"model": self.model, "input": inputs})
            resp.raise_for_status()
            data = resp.json()
            vectors = [d["embedding"] for d in sorted(data["data"], key=lambda d: d["index"])]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            ms = int((time.monotonic() - start) * 1000)
            self._record(purpose, "error", ms=ms, error=str(e)[:500], document_id=document_id)
            raise LLMUnavailable(f"embedding call failed: {e}") from e
        ms = int((time.monotonic() - start) * 1000)
        tokens = int((data.get("usage") or {}).get("prompt_tokens") or estimate)
        if len(vectors) != len(inputs) or any(len(v) != self.dim for v in vectors):
            self._record(
                purpose, "invalid_output", tokens, ms, "wrong count or dimension", document_id
            )
            raise LLMUnavailable(f"embedding model returned wrong shape (expected dim {self.dim})")
        self._record(purpose, "ok", tokens, ms, document_id=document_id)
        return vectors
