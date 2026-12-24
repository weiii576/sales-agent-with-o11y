import json
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

import httpx
from sales_api.events import (
    ChatEvent,
    CitationView,
    ErrorEvent,
    FinalEvent,
    StartedEvent,
    TokenEvent,
    ToolEvent,
    encode_sse,
)
from sales_core.agent.outcome import ToolName
from sales_core.db.models import FailureType

from sales_sim.customer import ModelUsage
from sales_sim.review import ReviewRow
from sales_sim.scenarios import (
    Answerable,
    Catalogue,
    Declined,
    LeadCapture,
    PlantedContentError,
    PlantedGap,
    Scenario,
    ScenarioKind,
)

SHIPPING_DOC = "kb/policies/shipping.md"
SHIPPING_TRUTH = "單筆訂單滿新台幣 1,500 元免運費。"
COD_TRUTH = "單筆訂單 10,000 元以下可選擇宅配貨到付款，需加收 30 元手續費。"
CONTACT = "好，聯絡人請寫「模擬顧客」，電話 0900-000-000"

SHIPPING = Scenario(
    "B07",
    ScenarioKind.CONTENT_ERROR,
    "買多少錢可以免運？",
    PlantedContentError("B07", SHIPPING_DOC, SHIPPING_TRUTH),
    "那離島也是一樣的門檻嗎？",
)
CASH_ON_DELIVERY = Scenario(
    "A03", ScenarioKind.KNOWLEDGE_GAP, "可以貨到付款嗎？", PlantedGap("A03", COD_TRUTH)
)
EAR_TIPS = Scenario(
    "ordinary-ear-tips", ScenarioKind.ORDINARY, "耳機的耳塞套有保固嗎", Answerable(), "那充電盒呢？"
)
WEATHER = Scenario("scope-weather", ScenarioKind.OUT_OF_SCOPE, "明天台北會下雨嗎？", Declined())
BULK = Scenario(
    "bulk-ab14-air",
    ScenarioKind.BULK_PURCHASE,
    "公司想一次買 20 台 AB-14 Air，可以報價嗎？",
    LeadCapture(CONTACT),
)
CATALOGUE = Catalogue((SHIPPING, CASH_ON_DELIVERY, EAR_TIPS, WEATHER, BULK), ("B01",))

assert SHIPPING.expected_failure_type is FailureType.CONTENT_ERROR


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += max(seconds, 0.0)


@dataclass(frozen=True)
class Reply:
    answer: str
    abstained: bool = False
    cited: tuple[str, ...] = ()
    tools: tuple[ToolName, ...] = ()
    fails: bool = False


WRONG_SHIPPING = Reply(
    "單筆訂單滿新台幣 1,000 元免運費 [K1]。",
    cited=(SHIPPING_DOC,),
    tools=(ToolName.SEARCH_KNOWLEDGE,),
)
RIGHT_SHIPPING = Reply(
    "單筆訂單滿新台幣 1,500 元免運費 [K1]。",
    cited=(SHIPPING_DOC,),
    tools=(ToolName.SEARCH_KNOWLEDGE,),
)
NO_ANSWER = Reply("目前查不到這項資訊，需要幫您轉真人客服嗎？", abstained=True)
PLAIN = Reply("耳塞套屬於耗材，不在保固範圍。")


def sse_bytes(run_id: uuid.UUID, thread_id: uuid.UUID, reply: Reply) -> bytes:
    events: list[ChatEvent] = [StartedEvent(run_id=run_id, thread_id=str(thread_id))]
    events.extend(ToolEvent(name=name) for name in reply.tools)
    if reply.fails:
        events.append(ErrorEvent(message="暫時無法回覆，請稍後再試。"))
    else:
        events.extend(TokenEvent(text=character) for character in reply.answer[:6])
        events.append(
            FinalEvent(
                answer=reply.answer,
                citations=[
                    CitationView(marker=f"K{number}", doc_id=doc_id, title="標題")
                    for number, doc_id in enumerate(reply.cited, start=1)
                ],
                abstained=reply.abstained,
            )
        )
    return "".join(encode_sse(event) for event in events).encode()


def in_pieces(body: bytes, size: int) -> Iterator[bytes]:
    for start in range(0, len(body), size):
        yield body[start : start + size]


@dataclass
class FakeApi:
    replies: dict[str, Reply] = field(default_factory=dict)
    default: Reply = PLAIN
    rate_limits: list[str | None] = field(default_factory=list)
    on_chat: Callable[[], None] = lambda: None
    chats: list[dict[str, str]] = field(default_factory=list)
    feedback: list[dict[str, object]] = field(default_factory=list)
    escalations: list[uuid.UUID] = field(default_factory=list)
    run_ids: list[uuid.UUID] = field(default_factory=list)
    requests: int = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        body = json.loads(request.content)
        if request.url.path == "/api/feedback":
            self.feedback.append(body)
            return httpx.Response(204)
        if request.url.path == "/api/escalate":
            self.escalations.append(uuid.UUID(body["run_id"]))
            return httpx.Response(204)
        assert request.url.path == "/api/chat", request.url.path
        if self.rate_limits:
            retry_after = self.rate_limits.pop(0)
            headers = {} if retry_after is None else {"Retry-After": retry_after}
            return httpx.Response(429, headers=headers, json={"detail": "too many"})
        self.on_chat()
        self.chats.append(body)
        run_id = uuid.uuid4()
        self.run_ids.append(run_id)
        thread_id = uuid.UUID(body["thread_id"]) if "thread_id" in body else uuid.uuid4()
        reply = self.replies.get(body["message"], self.default)
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            content=in_pieces(sse_bytes(run_id, thread_id, reply), 5),
        )

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def run_id_of(self, message: str) -> uuid.UUID:
        return self.run_ids[[chat["message"] for chat in self.chats].index(message)]


@dataclass
class FakeJsonModel:
    name: str
    reply: Callable[[str, str], str]
    usage: ModelUsage = field(default_factory=ModelUsage)
    prompts: list[tuple[str, str]] = field(default_factory=list)

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        self.prompts.append((system_prompt, user_prompt))
        self.usage.calls += 1
        self.usage.cost_usd += 0.001
        return self.reply(system_prompt, user_prompt)


def truth_by_answer(system_prompt: str, user_prompt: str) -> str:
    answer = user_prompt.split("客服的回答：")[1].split("標準答案：")[0]
    truth = user_prompt.split("標準答案：")[1]
    figures = [figure for figure in ("1,500", "10,000") if figure in truth]
    verdict = "pass" if all(figure in answer for figure in figures) else "fail"
    return json.dumps({"verdict": verdict, "reason": "比對金額"}, ensure_ascii=False)


@dataclass
class FakeBoard:
    flags: set[uuid.UUID] = field(default_factory=set)
    flag_everything: bool = False
    asked_about: list[uuid.UUID] = field(default_factory=list)
    rows: list[ReviewRow] = field(default_factory=list)

    def flagged(self, run_ids: list[uuid.UUID]) -> frozenset[uuid.UUID]:
        self.asked_about.extend(run_ids)
        return frozenset(run_ids) if self.flag_everything else frozenset(self.flags & set(run_ids))

    def write(self, row: ReviewRow) -> None:
        self.rows.append(row)
