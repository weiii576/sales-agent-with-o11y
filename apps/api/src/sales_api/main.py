import asyncio
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from functools import partial
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from langsmith import uuid7
from sales_core.agent.outcome import TurnOutcome
from sales_core.agent.runner import AnswerToken, ToolStarted, TurnRequest, hashed_user_id
from sales_core.detection.task import judge_task
from sales_core.feedback.signals import (
    Signal,
    escalated,
    rephrased,
    review_flags,
    turn_signals,
    user_score,
    write_signals,
)
from sales_core.settings import Settings
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from sales_api.admin import create_admin_router
from sales_api.background import BackgroundJobs
from sales_api.events import (
    ChatEvent,
    ErrorEvent,
    StartedEvent,
    TokenEvent,
    ToolEvent,
    encode_sse,
    final_event,
)
from sales_api.rate_limit import SlidingWindowLimiter
from sales_api.schemas import ChatRequest, EscalateRequest, FeedbackRequest, Health
from sales_api.services import Services, production_services

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    services: AbstractAsyncContextManager[Services] | None = None,
) -> FastAPI:
    resolved = settings or Settings()
    limiter = SlidingWindowLimiter(resolved.chat_requests_per_minute, window_seconds=60)
    jobs = BackgroundJobs()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with services or production_services(resolved) as opened:
            app.state.services = opened
            yield
            await jobs.drain()

    app = FastAPI(title="sales-agent", lifespan=lifespan)
    if resolved.trusted_proxies:
        app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=resolved.trusted_proxies)
    app.include_router(create_admin_router(resolved))

    def get_services(request: Request) -> Services:
        opened: Services = request.app.state.services
        return opened

    def limit_chat_rate(request: Request) -> None:
        client_ip = request.client.host if request.client else "unknown"
        if not limiter.allow(client_ip):
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "too many chat requests, try again in a minute",
                headers={"Retry-After": "60"},
            )

    def record_later_signal(opened: Services, run_id: uuid.UUID, signal: Signal) -> None:
        if review_flags([signal]):
            opened.jobs.request_review(run_id)
        write_signals(opened.feedback, run_id, [signal])

    def record_turn(opened: Services, turn: TurnRequest, outcome: TurnOutcome) -> None:
        signals = turn_signals(outcome)
        flags = write_signals(opened.feedback, turn.run_id, signals)
        opened.jobs.judge(judge_task(turn.run_id, turn.message, outcome, flagged=bool(flags)))
        opened.turn_log.close(turn.run_id, outcome)
        previous_run_id = opened.turn_log.rephrased_turn(turn.run_id)
        if previous_run_id is not None:
            record_later_signal(opened, previous_run_id, rephrased())

    async def chat_events(opened: Services, turn: TurnRequest) -> AsyncIterator[ChatEvent]:
        yield StartedEvent(run_id=turn.run_id, thread_id=turn.thread_id)
        try:
            async for event in opened.agent.astream(turn):
                match event:
                    case AnswerToken(text=text):
                        yield TokenEvent(text=text)
                    case ToolStarted(name=name):
                        yield ToolEvent(name=name)
                    case TurnOutcome() as outcome:
                        yield final_event(outcome)
                        jobs.spawn(
                            "record_turn",
                            partial(record_turn, opened, turn, outcome),
                        )
        except Exception:
            logger.exception("chat turn %s failed", turn.run_id)
            yield ErrorEvent(message="暫時無法回覆，請稍後再試。")

    def write_run_signal(opened: Services, run_id: uuid.UUID, signal: Signal) -> Response:
        if not opened.turn_log.exists(run_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown run_id")
        record_later_signal(opened, run_id, signal)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.get("/healthz")
    def healthz() -> Health:
        return Health(status="ok", app_version=resolved.app_version)

    @app.post("/api/chat", dependencies=[Depends(limit_chat_rate)])
    async def chat(
        body: ChatRequest, request: Request, opened: Annotated[Services, Depends(get_services)]
    ) -> StreamingResponse:
        client_ip = request.client.host if request.client else "unknown"
        turn = TurnRequest(
            run_id=uuid7(),
            thread_id=str(body.thread_id or uuid7()),
            user_id=hashed_user_id(
                body.client_id or client_ip, resolved.user_id_salt.get_secret_value()
            ),
            message=body.message,
        )
        await asyncio.to_thread(opened.turn_log.open, turn.run_id, turn.thread_id, turn.message)

        async def body_stream() -> AsyncIterator[str]:
            async for event in chat_events(opened, turn):
                yield encode_sse(event)

        return StreamingResponse(
            body_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/feedback", status_code=status.HTTP_204_NO_CONTENT)
    def feedback(
        body: FeedbackRequest, opened: Annotated[Services, Depends(get_services)]
    ) -> Response:
        return write_run_signal(opened, body.run_id, user_score(body.score, body.comment))

    @app.post("/api/escalate", status_code=status.HTTP_204_NO_CONTENT)
    def escalate(
        body: EscalateRequest, opened: Annotated[Services, Depends(get_services)]
    ) -> Response:
        return write_run_signal(opened, body.run_id, escalated())

    return app


app = create_app()
