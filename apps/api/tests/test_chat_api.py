import json
import os
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from sales_api.main import create_app
from sales_api.services import Services
from sales_core.agent.outcome import ToolOutput
from sales_core.agent.runner import Agent
from sales_core.agent.tools import AgentTools
from sales_core.db.models import Chunk, Product, SourceType, Turn
from sales_core.detection.task import JudgeTask
from sales_core.feedback.signals import Signal, SignalKey
from sales_core.feedback.turns import TurnLog, reviewed_turn
from sales_core.fixes.answers import AnswerIndex
from sales_core.judging.judges import JudgedTurn
from sales_core.retrieval.search import Retriever
from sales_core.settings import Settings
from sales_core.testing import (
    RecordingDetectionJobs,
    RecordingFeedbackSink,
    ScoresByContent,
    ScriptedChatModel,
    VectorsByText,
    direction,
    tool_call_reply,
)
from sqlalchemy import Engine, insert, select

WARRANTY = "耳機類產品保固｜保固期限\n耳機類產品保固 12 個月。"
QUESTION_VECTORS = {
    "可以貨到付款嗎？": direction(1.0, 0.0),
    "我想要貨到付款可以嗎": direction(0.95, 0.1),
    "下單後幾天會到": direction(0.0, 1.0),
}


@dataclass
class Harness:
    engine: Engine
    sink: RecordingFeedbackSink
    jobs: RecordingDetectionJobs
    settings: Settings

    @asynccontextmanager
    async def services(self, model: ScriptedChatModel) -> AsyncIterator[Services]:
        embedder = VectorsByText(QUESTION_VECTORS, default=direction(0.0, 0.0, 1.0))
        retriever = Retriever(self.engine, embedder, ScoresByContent({WARRANTY: 0.93}))
        yield Services(
            agent=Agent.build(
                settings=self.settings,
                engine=self.engine,
                model=model,
                tools=AgentTools(self.engine, retriever),
                checkpointer=InMemorySaver(),
                tracing=None,
            ),
            turn_log=TurnLog(self.engine, embedder, self.settings.rephrase_similarity_threshold),
            feedback=self.sink,
            jobs=self.jobs,
            answers=AnswerIndex(self.engine, embedder, Path("kb"), "test"),
            retriever=retriever,
            tracing=None,
        )

    def client(self, *replies: AIMessage, verdicts: list[bool] | None = None) -> TestClient:
        model = ScriptedChatModel(replies=list(replies), verdicts=verdicts or [])
        return TestClient(create_app(self.settings, self.services(model)))


@pytest.fixture
def harness(clean_database: Engine) -> Iterator[Harness]:
    with clean_database.begin() as connection:
        connection.execute(
            insert(Chunk).values(
                chunk_id="warranty",
                doc_id="kb/policies/warranty-earphones.md",
                source_type=SourceType.DOC,
                ordinal=0,
                embedded_text=WARRANTY,
                content=WARRANTY,
                embedding=direction(1.0),
                content_hash="warranty",
                source_version="test",
            )
        )
        connection.execute(
            insert(Product).values(
                model_number="AX-200",
                name="極光 AX-200",
                category="耳機",
                price_twd=3290,
                stock=64,
                specs={},
            )
        )
    yield Harness(
        engine=clean_database,
        sink=RecordingFeedbackSink(),
        jobs=RecordingDetectionJobs(),
        settings=Settings(_env_file=None, app_version="test", chat_requests_per_minute=5),
    )


def _events(body: str) -> list[tuple[str, dict[str, object]]]:
    events = []
    for block in body.strip().split("\n\n"):
        name, data = block.split("\n")
        events.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


def _chat(client: TestClient, message: str, **extra: object) -> list[tuple[str, dict[str, object]]]:
    response = client.post("/api/chat", json={"message": message, **extra})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    return _events(response.text)


def _run_id(events: list[tuple[str, dict[str, object]]]) -> uuid.UUID:
    return uuid.UUID(str(events[0][1]["run_id"]))


def test_chat_streams_run_id_tool_tokens_and_a_final_answer(harness: Harness) -> None:
    with harness.client(
        tool_call_reply("search_knowledge", query="耳機的保固期限多久"),
        AIMessage("耳機保固 12 個月 [K1]。"),
    ) as client:
        events = _chat(client, "耳機保固多久？")

    names = [name for name, _ in events]
    assert names[0] == "started"
    assert names[1] == "tool"
    assert set(names[2:-1]) == {"token"}
    assert names[-1] == "final"
    assert uuid.UUID(str(events[0][1]["run_id"])).version == 7
    assert uuid.UUID(str(events[0][1]["thread_id"]))
    assert events[1][1] == {"name": "search_knowledge"}
    assert "".join(str(data["text"]) for name, data in events if name == "token") == (
        "耳機保固 12 個月 [K1]。"
    )
    assert events[-1][1] == {
        "answer": "耳機保固 12 個月 [K1]。",
        "citations": [
            {
                "marker": "K1",
                "doc_id": "kb/policies/warranty-earphones.md",
                "title": "耳機類產品保固｜保固期限",
            }
        ],
        "abstained": False,
    }


def test_search_turn_writes_retrieval_signals_and_abstained(harness: Harness) -> None:
    with harness.client(
        tool_call_reply("search_knowledge", query="耳機的保固期限多久"),
        AIMessage("耳機保固 12 個月 [K1]。"),
    ) as client:
        run_id = _run_id(_chat(client, "耳機保固多久？"))

    assert harness.sink.for_run(run_id) == [
        Signal(SignalKey.RETRIEVAL_EMPTY, 0),
        Signal(SignalKey.RETRIEVAL_TOP_SCORE, 0.93),
        Signal(SignalKey.RETRIEVAL_ROUNDS, 1),
        Signal(SignalKey.ABSTAINED, 0),
    ]


def test_search_turn_stores_its_answer_and_the_document_it_cited(harness: Harness) -> None:
    with harness.client(
        tool_call_reply("search_knowledge", query="耳機的保固期限多久"),
        AIMessage("耳機保固 12 個月 [K1]。"),
    ) as client:
        run_id = _run_id(_chat(client, "耳機保固多久？"))

    turn = reviewed_turn(harness.engine, run_id)
    assert turn is not None and turn.record is not None
    assert turn.record.answer == "耳機保固 12 個月 [K1]。"
    assert [ref.doc_id for ref in turn.record.cited] == ["kb/policies/warranty-earphones.md"]
    assert turn.record.source_doc_ids == ("kb/policies/warranty-earphones.md",)


def test_product_only_turn_writes_no_retrieval_signals(harness: Harness) -> None:
    with harness.client(
        tool_call_reply("lookup_product", model_number="AX-200"),
        AIMessage("AX-200 售價 3,290 元。"),
    ) as client:
        run_id = _run_id(_chat(client, "AX-200 多少錢？"))

    assert harness.sink.for_run(run_id) == [Signal(SignalKey.ABSTAINED, 0)]


def test_abstaining_turn_is_reported_and_sent_for_review(harness: Harness) -> None:
    with harness.client(
        tool_call_reply("search_knowledge", query="可以寄到日本嗎"),
        AIMessage("目前沒有這項資訊，需要轉接真人客服嗎？"),
        verdicts=[True],
    ) as client:
        events = _chat(client, "可以寄到日本嗎？")

    assert events[-1][1]["abstained"] is True
    assert harness.sink.for_run(_run_id(events))[-2:] == [
        Signal(SignalKey.ABSTAINED, 1),
        Signal(SignalKey.NEEDS_REVIEW, 1, "abstained = 1"),
    ]


def test_thumbs_down_writes_user_score_and_review_request(harness: Harness) -> None:
    with harness.client(AIMessage("您好。")) as client:
        run_id = _run_id(_chat(client, "嗨"))
        response = client.post(
            "/api/feedback", json={"run_id": str(run_id), "score": 0, "comment": "沒有回答到"}
        )

    assert response.status_code == 204
    assert harness.sink.for_run(run_id)[-2:] == [
        Signal(SignalKey.USER_SCORE, 0, "沒有回答到"),
        Signal(SignalKey.NEEDS_REVIEW, 1, "user_score = 0：沒有回答到"),
    ]


def test_thumbs_up_writes_only_user_score(harness: Harness) -> None:
    with harness.client(AIMessage("您好。")) as client:
        run_id = _run_id(_chat(client, "嗨"))
        response = client.post("/api/feedback", json={"run_id": str(run_id), "score": 1})

    assert response.status_code == 204
    assert harness.sink.for_run(run_id) == [
        Signal(SignalKey.ABSTAINED, 0),
        Signal(SignalKey.USER_SCORE, 1),
    ]


def test_escalation_writes_escalated_and_review_request(harness: Harness) -> None:
    with harness.client(AIMessage("您好。")) as client:
        run_id = _run_id(_chat(client, "嗨"))
        response = client.post("/api/escalate", json={"run_id": str(run_id)})

    assert response.status_code == 204
    assert harness.sink.for_run(run_id)[-2:] == [
        Signal(SignalKey.ESCALATED, 1),
        Signal(SignalKey.NEEDS_REVIEW, 1, "escalated = 1"),
    ]


def test_rephrased_question_marks_the_previous_run(harness: Harness) -> None:
    with harness.client(AIMessage("目前沒有這項資訊。"), AIMessage("目前沒有這項資訊。")) as client:
        first = _chat(client, "可以貨到付款嗎？")
        thread_id = first[0][1]["thread_id"]
        second = _chat(client, "我想要貨到付款可以嗎", thread_id=thread_id)

    assert second[0][1]["thread_id"] == thread_id
    assert harness.sink.for_run(_run_id(first)) == [
        Signal(SignalKey.ABSTAINED, 0),
        Signal(SignalKey.REPHRASED, 1),
        Signal(SignalKey.NEEDS_REVIEW, 1, "rephrased = 1"),
    ]
    assert harness.sink.for_run(_run_id(second)) == [Signal(SignalKey.ABSTAINED, 0)]


def test_different_follow_up_does_not_mark_the_previous_run(harness: Harness) -> None:
    with harness.client(AIMessage("目前沒有這項資訊。"), AIMessage("一到三天。")) as client:
        first = _chat(client, "可以貨到付款嗎？")
        _chat(client, "下單後幾天會到", thread_id=first[0][1]["thread_id"])

    assert harness.sink.for_run(_run_id(first)) == [Signal(SignalKey.ABSTAINED, 0)]


def test_turn_is_stored_with_the_customer_message(harness: Harness) -> None:
    with harness.client(AIMessage("您好。")) as client:
        events = _chat(client, "  嗨  ")

    with harness.engine.connect() as connection:
        stored = connection.execute(select(Turn.run_id, Turn.thread_id, Turn.message)).one()
    assert (stored.run_id, stored.thread_id, stored.message) == (
        _run_id(events),
        events[0][1]["thread_id"],
        "嗨",
    )


def test_model_failure_ends_the_stream_with_an_error_event(harness: Harness) -> None:
    with harness.client() as client:
        events = _chat(client, "嗨")

    assert [name for name, _ in events] == ["started", "error"]
    assert harness.sink.written == []


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"message": ""},
        {"message": "   "},
        {"message": "字" * 2001},
        {"message": "嗨", "thread_id": "not-a-uuid"},
        {"message": "嗨", "unexpected": True},
    ],
)
def test_invalid_chat_request_is_rejected(harness: Harness, body: dict[str, object]) -> None:
    with harness.client() as client:
        response = client.post("/api/chat", json=body)

    assert response.status_code == 422


@pytest.mark.parametrize("score", [2, -1, 0.5, "up", None])
def test_feedback_score_must_be_zero_or_one(harness: Harness, score: object) -> None:
    with harness.client() as client:
        response = client.post("/api/feedback", json={"run_id": str(uuid.uuid4()), "score": score})

    assert response.status_code == 422


def test_feedback_for_an_unknown_run_is_not_found(harness: Harness) -> None:
    with harness.client() as client:
        feedback = client.post("/api/feedback", json={"run_id": str(uuid.uuid4()), "score": 0})
        escalate = client.post("/api/escalate", json={"run_id": str(uuid.uuid4())})

    assert (feedback.status_code, escalate.status_code) == (404, 404)
    assert harness.sink.written == []


def test_chat_is_rate_limited_per_client(harness: Harness) -> None:
    replies = [AIMessage("您好。") for _ in range(5)]
    with harness.client(*replies) as client:
        accepted = [client.post("/api/chat", json={"message": "嗨"}) for _ in range(5)]
        rejected = client.post("/api/chat", json={"message": "嗨"})
        health = client.get("/healthz")

    assert [response.status_code for response in accepted] == [200] * 5
    assert rejected.status_code == 429
    assert rejected.headers["retry-after"] == "60"
    assert health.status_code == 200


LOAD_BALANCER = ("10.42.0.9", 50000)
VISITOR = "203.0.113.5"


def _chat_statuses(
    harness: Harness, peer: tuple[str, int], trusted_proxies: str, forwarded_for: list[str]
) -> list[int]:
    settings = harness.settings.model_copy(
        update={"chat_requests_per_minute": 1, "trusted_proxies": trusted_proxies}
    )
    model = ScriptedChatModel(replies=[AIMessage("您好。") for _ in forwarded_for], verdicts=[])
    with TestClient(create_app(settings, harness.services(model)), client=peer) as client:
        return [
            client.post(
                "/api/chat", json={"message": "嗨"}, headers={"X-Forwarded-For": header}
            ).status_code
            for header in forwarded_for
        ]


def test_visitors_behind_a_trusted_proxy_are_limited_separately(harness: Harness) -> None:
    statuses = _chat_statuses(
        harness, LOAD_BALANCER, "10.42.0.0/24", [VISITOR, "203.0.113.6", VISITOR]
    )

    assert statuses == [200, 200, 429]


def test_address_a_visitor_puts_in_front_of_the_proxy_entry_is_ignored(harness: Harness) -> None:
    statuses = _chat_statuses(
        harness, LOAD_BALANCER, "10.42.0.0/24", [f"1.1.1.1, {VISITOR}", f"2.2.2.2, {VISITOR}"]
    )

    assert statuses == [200, 429]


def test_forwarded_address_from_an_untrusted_peer_is_ignored(harness: Harness) -> None:
    statuses = _chat_statuses(
        harness, ("198.51.100.7", 50000), "10.42.0.0/24", ["203.0.113.5", "203.0.113.6"]
    )

    assert statuses == [200, 429]


def test_forwarded_address_is_ignored_when_no_proxy_is_trusted(harness: Harness) -> None:
    statuses = _chat_statuses(harness, LOAD_BALANCER, "", ["203.0.113.5", "203.0.113.6"])

    assert statuses == [200, 429]


SSE_FIXTURES = Path(__file__).resolve().parents[3] / "contracts" / "chat-sse"
FIXTURE_THREAD_ID = "0194f3a0-0000-7000-8000-0000000000aa"
FIXTURE_RUN_ID = uuid.UUID("0194f3a0-0000-7000-8000-000000000001")


@dataclass(frozen=True)
class RecordedTurn:
    message: str
    replies: tuple[AIMessage, ...]
    abstained: bool = False


RECORDED_TURNS = {
    "knowledge": RecordedTurn(
        "耳機保固多久？",
        (
            tool_call_reply("search_knowledge", query="耳機的保固期限多久"),
            AIMessage("耳機保固 **12 個月** [K1]。\n\n- 自發票日起算\n- 人為損壞不在範圍內"),
        ),
    ),
    "product": RecordedTurn(
        "AX-200 多少錢？",
        (
            tool_call_reply("lookup_product", model_number="AX-200"),
            AIMessage("`AX-200` 售價 3,290 元，目前有庫存。"),
        ),
    ),
    "abstained": RecordedTurn(
        "可以寄到日本嗎？",
        (
            tool_call_reply("search_knowledge", query="可以寄到日本嗎"),
            AIMessage("目前沒有這項資訊，需要轉接真人客服嗎？"),
        ),
        abstained=True,
    ),
    "preamble": RecordedTurn(
        "耳機保固多久？",
        (
            AIMessage(
                content="我幫您查一下。",
                tool_calls=[
                    {
                        "name": "search_knowledge",
                        "args": {"query": "耳機的保固期限多久"},
                        "id": "call_preamble",
                    }
                ],
            ),
            AIMessage("耳機保固 12 個月 [K1]。"),
        ),
    ),
    "error": RecordedTurn("嗨", ()),
}


@pytest.mark.parametrize("name", sorted(RECORDED_TURNS))
def test_sse_stream_matches_the_fixture_the_web_client_parses(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    turn = RECORDED_TURNS[name]
    monkeypatch.setattr("sales_api.main.uuid7", lambda: FIXTURE_RUN_ID)
    with harness.client(*turn.replies, verdicts=[turn.abstained]) as client:
        response = client.post(
            "/api/chat", json={"message": turn.message, "thread_id": FIXTURE_THREAD_ID}
        )
    assert response.status_code == 200

    fixture = SSE_FIXTURES / f"{name}.sse"
    if os.environ.get("UPDATE_SSE_FIXTURES"):
        fixture.parent.mkdir(parents=True, exist_ok=True)
        fixture.write_bytes(response.content)
    assert fixture.exists(), f"{fixture} is missing, run make sse-fixtures"
    assert response.content == fixture.read_bytes(), (
        f"{fixture.name} no longer matches what /api/chat streams. "
        "Run make sse-fixtures, then update apps/web/lib/chat/events.ts to parse the new format."
    )


def test_search_turn_is_handed_to_the_judges_with_its_question_context_and_answer(
    harness: Harness,
) -> None:
    with harness.client(
        tool_call_reply("search_knowledge", query="耳機的保固期限多久"),
        AIMessage("耳機保固 12 個月 [K1]。"),
    ) as client:
        run_id = _run_id(_chat(client, "耳機保固多久？"))

    assert harness.jobs.judge_tasks == [
        JudgeTask(
            run_id=run_id,
            turn=JudgedTurn(
                question="耳機保固多久？",
                tool_outputs=(
                    ToolOutput(
                        tool="search_knowledge",
                        arguments='{"query": "耳機的保固期限多久"}',
                        content=f"[K1]\n{WARRANTY}",
                    ),
                ),
                answer="耳機保固 12 個月 [K1]。",
            ),
            flagged=False,
        )
    ]
    assert harness.jobs.review_requests == []


def test_product_rows_are_part_of_what_the_judges_see(harness: Harness) -> None:
    with harness.client(
        tool_call_reply("lookup_product", model_number="AX-200"),
        AIMessage("AX-200 售價 3,290 元。"),
    ) as client:
        _chat(client, "AX-200 多少錢？")

    [output] = harness.jobs.judge_tasks[0].turn.tool_outputs
    assert output.tool == "lookup_product"
    assert output.arguments == '{"model_number": "AX-200"}'
    assert '"價格（新台幣）": 3290' in output.content


def test_turn_without_a_tool_call_is_handed_to_the_judges_with_no_context(
    harness: Harness,
) -> None:
    with harness.client(AIMessage("您好。")) as client:
        _chat(client, "嗨")

    [task] = harness.jobs.judge_tasks
    assert task.turn == JudgedTurn(question="嗨", tool_outputs=(), answer="您好。")
    assert task.flagged is False


def test_abstaining_turn_is_handed_to_the_judges_as_flagged(
    harness: Harness,
) -> None:
    with harness.client(
        tool_call_reply("search_knowledge", query="可以寄到日本嗎"),
        AIMessage("目前沒有這項資訊，需要轉接真人客服嗎？"),
        verdicts=[True],
    ) as client:
        _chat(client, "可以寄到日本嗎？")

    assert [task.flagged for task in harness.jobs.judge_tasks] == [True]


def test_thumbs_down_and_escalation_request_review_and_thumbs_up_does_not(
    harness: Harness,
) -> None:
    with harness.client(AIMessage("您好。"), AIMessage("您好。"), AIMessage("您好。")) as client:
        disliked = _run_id(_chat(client, "嗨"))
        liked = _run_id(_chat(client, "哈囉"))
        escalated = _run_id(_chat(client, "有人在嗎"))
        client.post("/api/feedback", json={"run_id": str(disliked), "score": 0})
        client.post("/api/feedback", json={"run_id": str(liked), "score": 1})
        client.post("/api/escalate", json={"run_id": str(escalated)})

    assert harness.jobs.review_requests == [disliked, escalated]


def test_rephrased_question_requests_review_of_the_previous_run(harness: Harness) -> None:
    with harness.client(AIMessage("目前沒有這項資訊。"), AIMessage("目前沒有這項資訊。")) as client:
        first = _chat(client, "可以貨到付款嗎？")
        _chat(client, "我想要貨到付款可以嗎", thread_id=first[0][1]["thread_id"])

    assert harness.jobs.review_requests == [_run_id(first)]


def test_failed_turn_is_not_handed_to_the_judges(harness: Harness) -> None:
    with harness.client() as client:
        _chat(client, "嗨")

    assert harness.jobs.judge_tasks == []
