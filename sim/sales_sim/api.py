import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx

from sales_sim.sse import (
    Error,
    Final,
    SseDecoder,
    Started,
    Tool,
    parse_chat_event,
)

WINDOW_SECONDS = 60.0
DEFAULT_RETRY_AFTER_SECONDS = 60.0
CHAT_TIMEOUT_SECONDS = 120.0

type Clock = Callable[[], float]
type Sleep = Callable[[float], None]


class ApiError(RuntimeError):
    pass


class Pacer:
    def __init__(self, per_minute: int, clock: Clock, sleep: Sleep) -> None:
        if per_minute < 1:
            raise ValueError("the pacer needs room for at least one request a minute")
        self._per_minute = per_minute
        self._clock = clock
        self._sleep = sleep
        self._sent: deque[float] = deque()
        self.history: list[float] = []

    def wait_for_a_slot(self) -> None:
        self._forget_old(self._clock())
        if len(self._sent) >= self._per_minute:
            self._sleep(self._sent[0] + WINDOW_SECONDS - self._clock())
            self._forget_old(self._clock())
        now = self._clock()
        self._sent.append(now)
        self.history.append(now)

    def _forget_old(self, now: float) -> None:
        while self._sent and self._sent[0] <= now - WINDOW_SECONDS:
            self._sent.popleft()

    @property
    def busiest_minute(self) -> int:
        return max(
            (
                sum(1 for later in self.history[index:] if later < start + WINDOW_SECONDS)
                for index, start in enumerate(self.history)
            ),
            default=0,
        )


@dataclass(frozen=True)
class Answered:
    run_id: uuid.UUID
    thread_id: uuid.UUID
    answer: str
    abstained: bool
    cited_doc_ids: tuple[str, ...]
    tools: tuple[str, ...]


@dataclass(frozen=True)
class Failed:
    run_id: uuid.UUID | None
    thread_id: uuid.UUID | None
    reason: str


type ChatOutcome = Answered | Failed


@dataclass
class ApiCounts:
    chat_requests: int = 0
    rate_limited: int = 0
    waited_for_rate_limit_seconds: float = 0.0


@dataclass
class ChatApi:
    client: httpx.Client
    pacer: Pacer
    sleep: Sleep = time.sleep
    rate_limit_retries: int = 3
    counts: ApiCounts = field(default_factory=ApiCounts)

    def chat(self, message: str, client_id: str, thread_id: uuid.UUID | None) -> ChatOutcome:
        body: dict[str, str] = {"message": message, "client_id": client_id}
        if thread_id is not None:
            body["thread_id"] = str(thread_id)
        for _attempt in range(self.rate_limit_retries + 1):
            self.pacer.wait_for_a_slot()
            self.counts.chat_requests += 1
            with self.client.stream(
                "POST", "/api/chat", json=body, timeout=CHAT_TIMEOUT_SECONDS
            ) as response:
                if response.status_code == httpx.codes.TOO_MANY_REQUESTS:
                    wait = _retry_after(response)
                    self.counts.rate_limited += 1
                    self.counts.waited_for_rate_limit_seconds += wait
                    self.sleep(wait)
                    continue
                if response.status_code != httpx.codes.OK:
                    raise ApiError(f"POST /api/chat answered HTTP {response.status_code}")
                return _read_turn(response)
        raise ApiError(
            f"POST /api/chat answered HTTP 429 {self.rate_limit_retries + 1} times in a row"
        )

    def thumbs(self, run_id: uuid.UUID, score: int, comment: str | None) -> bool:
        body: dict[str, object] = {"run_id": str(run_id), "score": score}
        if comment is not None:
            body["comment"] = comment
        return self._delivered("/api/feedback", body)

    def escalate(self, run_id: uuid.UUID) -> bool:
        return self._delivered("/api/escalate", {"run_id": str(run_id)})

    def _delivered(self, path: str, body: dict[str, object]) -> bool:
        return self.client.post(path, json=body).status_code == httpx.codes.NO_CONTENT


def _retry_after(response: httpx.Response) -> float:
    try:
        return max(float(response.headers["Retry-After"]), 0.0)
    except (KeyError, ValueError):
        return DEFAULT_RETRY_AFTER_SECONDS


def _read_turn(response: httpx.Response) -> ChatOutcome:
    decoder = SseDecoder()
    started: Started | None = None
    tools: list[str] = []
    for chunk in response.iter_bytes():
        for message in decoder.feed(chunk):
            match parse_chat_event(message):
                case Started() as event:
                    started = event
                case Tool(name=name):
                    tools.append(name)
                case Final() as final:
                    if started is None:
                        raise ApiError("the chat stream sent final before started")
                    return Answered(
                        run_id=started.run_id,
                        thread_id=started.thread_id,
                        answer=final.answer,
                        abstained=final.abstained,
                        cited_doc_ids=tuple(
                            dict.fromkeys(citation.doc_id for citation in final.citations)
                        ),
                        tools=tuple(tools),
                    )
                case Error(message=reason):
                    return _failed(started, f"the API sent an error event: {reason}")
                case _:
                    pass
    return _failed(started, "the chat stream ended without a final event")


def _failed(started: Started | None, reason: str) -> Failed:
    if started is None:
        return Failed(None, None, reason)
    return Failed(started.run_id, started.thread_id, reason)
