"""FastAPI application. Run locally with:  uv run uvicorn apc.api.app:app --port 8000"""

from __future__ import annotations

import asyncio
import logging
import secrets
import uuid
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from apc.api.limits import (
    QuestionRejected,
    RateLimiter,
    client_hash,
    client_ip,
    normalise_question,
)
from apc.api.service import QAService
from apc.config import Settings, get_settings
from apc.qa.compose import Answer

log = logging.getLogger(__name__)


class AskRequest(BaseModel):
    # The hard cap here only stops abuse early; the configured limit is checked after
    # normalisation so whitespace padding can't sneak past it.
    question: str = Field(min_length=1, max_length=4000)


class AskResponse(Answer):
    latency_ms: int


def create_app(settings: Settings | None = None, service: QAService | None = None) -> FastAPI:
    s = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.service = service or QAService.from_settings(s)
        app.state.limiter = RateLimiter(s.api_rate_per_minute, s.api_rate_burst)
        app.state.salt = secrets.token_hex(16)  # per-process: hashes can't be joined later
        yield

    app = FastAPI(
        title="Ask Pakistan's Companies",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=s.api_cors_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["content-type"],
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    def _client(request: Request) -> str:
        ip = client_ip(
            request.client.host if request.client else None,
            request.headers.get("x-forwarded-for"),
            s.api_trusted_proxies,
        )
        return client_hash(ip, request.app.state.salt)

    @app.post("/api/ask", response_model=AskResponse)
    async def ask(body: AskRequest, request: Request) -> Any:
        who = _client(request)
        wait = request.app.state.limiter.check(who)
        if wait:
            return JSONResponse(
                status_code=429,
                headers={"Retry-After": str(int(wait) + 1)},
                content={"detail": "Too many questions; please wait a moment."},
            )
        try:
            question = normalise_question(body.question, s.api_max_question_chars)
        except QuestionRejected as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        loop = asyncio.get_running_loop()
        start = loop.time()
        try:
            answer = await asyncio.wait_for(
                run_in_threadpool(request.app.state.service.ask, question, who),
                timeout=s.api_request_timeout_seconds,
            )
        except TimeoutError:
            # The worker thread is bounded by DB statement and LLM timeouts.
            return JSONResponse(
                status_code=504, content={"detail": "The question took too long to answer."}
            )
        latency = int((loop.time() - start) * 1000)
        return AskResponse(**answer.model_dump(), latency_ms=latency)

    @app.get("/api/companies")
    async def companies(request: Request) -> Any:
        return await run_in_threadpool(request.app.state.service.companies)

    @app.get("/api/health")
    async def health(request: Request) -> Any:
        return await run_in_threadpool(request.app.state.service.health)

    @app.get("/api/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/documents/{document_id}/pdf")
    async def document_pdf(document_id: str, request: Request) -> Response:
        try:
            doc_id = str(uuid.UUID(document_id))
        except ValueError as e:
            raise HTTPException(status_code=404, detail="unknown document") from e
        svc: QAService = request.app.state.service
        doc = await run_in_threadpool(svc.document, doc_id)
        if not doc:
            raise HTTPException(status_code=404, detail="unknown document")
        from apc.storage import ObjectStore

        data = await run_in_threadpool(ObjectStore.from_settings(s).get_bytes, doc["object_key"])
        filename = f"{doc['ticker']}-FY{doc['fiscal_year']}.pdf"
        return Response(
            content=data,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'inline; filename="{filename}"',
                "Cache-Control": "public, max-age=86400, immutable",  # content-addressed
                "ETag": f'"{doc["sha256"]}"',
            },
        )

    return app


app = create_app()
