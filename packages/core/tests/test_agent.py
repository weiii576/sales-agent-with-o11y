import json
import os
import uuid

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from sales_core.agent.outcome import ToolName, TurnOutcome, turn_outcome
from sales_core.agent.prompt import prompt_version
from sales_core.agent.runner import (
    Agent,
    AnswerToken,
    ToolStarted,
    TurnRequest,
    make_chat_model,
)
from sales_core.agent.tools import PRODUCT_ROW_LIMIT, AgentTools
from sales_core.db.models import Chunk, IndexState, Lead, Product, SourceType
from sales_core.feedback.signals import Signal, SignalKey, turn_signals
from sales_core.retrieval.search import Retriever
from sales_core.settings import Settings
from sales_core.testing import (
    ScoresByContent,
    ScriptedChatModel,
    VectorsByText,
    direction,
    tool_call_reply,
)
from sqlalchemy import Engine, insert, select, update

LIVE_KEY = os.environ.get("DEEPINFRA_API_KEY") or None
WARRANTY = "耳機類產品保固｜保固期限\n耳機類產品保固 12 個月。"
SHIPPING = "配送說明｜運費\n單筆訂單滿 1,000 元免運費。"


def _add_chunk(engine: Engine, chunk_id: str, doc_id: str, content: str) -> None:
    with engine.begin() as connection:
        connection.execute(
            insert(Chunk).values(
                chunk_id=chunk_id,
                doc_id=doc_id,
                source_type=SourceType.DOC,
                ordinal=0,
                embedded_text=content,
                content=content,
                embedding=direction(1.0),
                content_hash=chunk_id,
                source_version="test",
            )
        )


def _add_product(
    engine: Engine, model_number: str, category: str, price_twd: int, stock: int
) -> None:
    with engine.begin() as connection:
        connection.execute(
            insert(Product).values(
                model_number=model_number,
                name=f"極光 {model_number}",
                category=category,
                price_twd=price_twd,
                stock=stock,
                specs={"充電": "33W 快充"},
            )
        )


def _tools(engine: Engine) -> AgentTools:
    retriever = Retriever(
        engine,
        VectorsByText({}, default=direction(1.0)),
        ScoresByContent({WARRANTY: 0.93, SHIPPING: 0.41}),
    )
    return AgentTools(engine, retriever)


def _agent(engine: Engine, model: ScriptedChatModel) -> Agent:
    return Agent.build(
        settings=Settings(_env_file=None, app_version="test"),
        engine=engine,
        model=model,
        tools=_tools(engine),
        checkpointer=InMemorySaver(),
        tracing=None,
    )


def _turn(message: str, thread_id: str = "thread-1") -> TurnRequest:
    return TurnRequest(run_id=uuid.uuid4(), thread_id=thread_id, user_id="user", message=message)


def _lookup(engine: Engine, **arguments: object) -> str:
    tool = next(
        tool for tool in _tools(engine).as_langchain_tools() if tool.name == ToolName.LOOKUP_PRODUCT
    )
    return str(tool.invoke(arguments))


def test_search_turn_cites_the_chunks_behind_its_markers(clean_database: Engine) -> None:
    _add_chunk(clean_database, "warranty", "kb/policies/warranty-earphones.md", WARRANTY)
    _add_chunk(clean_database, "shipping", "kb/policies/shipping.md", SHIPPING)
    model = ScriptedChatModel(
        replies=[
            tool_call_reply("search_knowledge", query="耳機的保固期限多久"),
            AIMessage("耳機保固 12 個月 [K1]。"),
        ]
    )

    outcome = _agent(clean_database, model).run(_turn("耳機保固多久？"))

    assert outcome.answer == "耳機保固 12 個月 [K1]。"
    assert [(c.marker, c.chunk_id, c.doc_id, c.title) for c in outcome.citations] == [
        ("K1", "warranty", "kb/policies/warranty-earphones.md", "耳機類產品保固｜保固期限")
    ]
    assert outcome.tools_called == (ToolName.SEARCH_KNOWLEDGE,)
    assert outcome.searches[0].query == "耳機的保固期限多久"


def test_model_sees_each_passage_labelled_with_its_marker(clean_database: Engine) -> None:
    _add_chunk(clean_database, "warranty", "kb/policies/warranty-earphones.md", WARRANTY)
    _add_chunk(clean_database, "shipping", "kb/policies/shipping.md", SHIPPING)
    model = ScriptedChatModel(
        replies=[tool_call_reply("search_knowledge", query="耳機保固"), AIMessage("好的。")]
    )

    _agent(clean_database, model).run(_turn("耳機保固多久？"))

    passages = model.prompts[1][-1]
    assert isinstance(model.prompts[1][0], SystemMessage)
    assert isinstance(passages, ToolMessage)
    assert passages.content == f"[K1]\n{WARRANTY}\n\n[K2]\n{SHIPPING}"


def test_marker_the_search_never_issued_is_not_a_citation(clean_database: Engine) -> None:
    _add_chunk(clean_database, "warranty", "kb/policies/warranty-earphones.md", WARRANTY)
    model = ScriptedChatModel(
        replies=[
            tool_call_reply("search_knowledge", query="耳機保固"),
            AIMessage("保固 12 個月 [K1]，並可延長 [K9]。"),
        ]
    )

    outcome = _agent(clean_database, model).run(_turn("耳機保固多久？"))

    assert [citation.marker for citation in outcome.citations] == ["K1"]


def test_search_turn_reports_retrieval_signals_and_abstention(clean_database: Engine) -> None:
    _add_chunk(clean_database, "warranty", "kb/policies/warranty-earphones.md", WARRANTY)
    _add_chunk(clean_database, "shipping", "kb/policies/shipping.md", SHIPPING)
    model = ScriptedChatModel(
        replies=[
            tool_call_reply("search_knowledge", query="耳機保固"),
            tool_call_reply("search_knowledge", query="耳機保固期限"),
            AIMessage("耳機保固 12 個月 [K1]。"),
        ]
    )

    outcome = _agent(clean_database, model).run(_turn("耳機保固多久？"))

    assert turn_signals(outcome) == (
        Signal(SignalKey.RETRIEVAL_EMPTY, 0),
        Signal(SignalKey.RETRIEVAL_TOP_SCORE, 0.93),
        Signal(SignalKey.RETRIEVAL_ROUNDS, 2),
        Signal(SignalKey.ABSTAINED, 0),
    )


def test_search_that_finds_nothing_reports_an_empty_retrieval(clean_database: Engine) -> None:
    model = ScriptedChatModel(
        replies=[tool_call_reply("search_knowledge", query="耳機保固"), AIMessage("查不到。")],
        verdicts=[True],
    )

    outcome = _agent(clean_database, model).run(_turn("耳機保固多久？"))

    assert turn_signals(outcome) == (
        Signal(SignalKey.RETRIEVAL_EMPTY, 1),
        Signal(SignalKey.RETRIEVAL_TOP_SCORE, 0.0),
        Signal(SignalKey.RETRIEVAL_ROUNDS, 1),
        Signal(SignalKey.ABSTAINED, 1),
    )


def test_product_only_turn_reports_no_retrieval_signals(clean_database: Engine) -> None:
    _add_product(clean_database, "AX-200", "耳機", 3290, 64)
    model = ScriptedChatModel(
        replies=[
            tool_call_reply("lookup_product", model_number="AX-200"),
            AIMessage("AX-200 售價 3,290 元，有現貨。"),
        ]
    )

    outcome = _agent(clean_database, model).run(_turn("AX-200 多少錢？"))

    assert outcome.tools_called == (ToolName.LOOKUP_PRODUCT,)
    assert outcome.citations == ()
    assert turn_signals(outcome) == (Signal(SignalKey.ABSTAINED, 0),)


def test_abstaining_turn_is_flagged(clean_database: Engine) -> None:
    _add_chunk(clean_database, "shipping", "kb/policies/shipping.md", SHIPPING)
    model = ScriptedChatModel(
        replies=[
            tool_call_reply("search_knowledge", query="可以寄到日本嗎"),
            AIMessage("目前沒有這項資訊，需要轉接真人客服嗎？"),
        ],
        verdicts=[True],
    )

    outcome = _agent(clean_database, model).run(_turn("可以寄到日本嗎？"))

    assert outcome.abstained is True
    assert turn_signals(outcome)[-1] == Signal(SignalKey.ABSTAINED, 1)


def test_follow_up_turn_keeps_the_conversation_and_continues_the_markers(
    clean_database: Engine,
) -> None:
    _add_chunk(clean_database, "warranty", "kb/policies/warranty-earphones.md", WARRANTY)
    _add_chunk(clean_database, "shipping", "kb/policies/shipping.md", SHIPPING)
    model = ScriptedChatModel(
        replies=[
            tool_call_reply("search_knowledge", query="耳機保固"),
            AIMessage("耳機保固 12 個月 [K1]。"),
            tool_call_reply("search_knowledge", query="運費"),
            AIMessage("滿 1,000 元免運 [K4]，耳機保固 12 個月 [K1]。"),
        ]
    )
    agent = _agent(clean_database, model)

    agent.run(_turn("耳機保固多久？"))
    outcome = agent.run(_turn("那運費呢？"))

    earlier_questions = [m.content for m in model.prompts[2] if isinstance(m, HumanMessage)]
    assert earlier_questions == ["耳機保固多久？", "那運費呢？"]
    assert [(c.marker, c.chunk_id) for c in outcome.citations] == [
        ("K4", "shipping"),
        ("K1", "warranty"),
    ]
    assert [passage.marker for passage in outcome.searches[0].passages] == ["K3", "K4"]


def test_separate_threads_do_not_share_a_conversation(clean_database: Engine) -> None:
    model = ScriptedChatModel(replies=[AIMessage("您好。"), AIMessage("您好。")])
    agent = _agent(clean_database, model)

    agent.run(_turn("第一位顧客", thread_id="thread-a"))
    agent.run(_turn("第二位顧客", thread_id="thread-b"))

    assert [m.content for m in model.prompts[1] if isinstance(m, HumanMessage)] == ["第二位顧客"]


def test_create_lead_stores_the_contact_under_the_thread(clean_database: Engine) -> None:
    model = ScriptedChatModel(
        replies=[
            tool_call_reply(
                "create_lead", name="王小明", contact="0912-345-678", interest="AB-14 Air 20 台"
            ),
            AIMessage("已為您記錄，專人會與您聯繫。"),
        ]
    )

    outcome = _agent(clean_database, model).run(_turn("我是王小明，電話 0912-345-678", "thread-7"))

    with clean_database.connect() as connection:
        leads = connection.execute(
            select(Lead.thread_id, Lead.name, Lead.contact, Lead.interest)
        ).all()
    assert [tuple(lead) for lead in leads] == [
        ("thread-7", "王小明", "0912-345-678", "AB-14 Air 20 台")
    ]
    assert outcome.tools_called == (ToolName.CREATE_LEAD,)


def test_tool_call_with_invalid_arguments_is_reported_back_to_the_model(
    clean_database: Engine,
) -> None:
    model = ScriptedChatModel(
        replies=[
            tool_call_reply("create_lead", name="王小明", contact="", interest="筆電"),
            AIMessage("請問方便留下電話或 email 嗎？"),
        ]
    )

    outcome = _agent(clean_database, model).run(_turn("我是王小明"))

    rejection = model.prompts[1][-1]
    assert isinstance(rejection, ToolMessage)
    assert rejection.status == "error"
    assert "contact" in str(rejection.content)
    assert outcome.answer == "請問方便留下電話或 email 嗎？"
    with clean_database.connect() as connection:
        assert connection.execute(select(Lead.id)).all() == []


def test_simplified_characters_in_the_answer_are_converted(clean_database: Engine) -> None:
    model = ScriptedChatModel(replies=[AIMessage("这个产品在台灣有保固。")])

    outcome = _agent(clean_database, model).run(_turn("有保固嗎"))

    assert outcome.answer == "這個產品在台灣有保固。"


@pytest.mark.anyio
async def test_streamed_turn_yields_tokens_tool_starts_and_the_outcome(
    clean_database: Engine,
) -> None:
    _add_chunk(clean_database, "warranty", "kb/policies/warranty-earphones.md", WARRANTY)
    model = ScriptedChatModel(
        replies=[
            tool_call_reply("search_knowledge", query="耳機保固"),
            AIMessage("保固 12 个月 [K1]。"),
        ]
    )

    events = [event async for event in _agent(clean_database, model).astream(_turn("保固？"))]

    assert events[0] == ToolStarted(ToolName.SEARCH_KNOWLEDGE)
    tokens = [event.text for event in events[1:-1] if isinstance(event, AnswerToken)]
    assert "".join(tokens) == "保固 12 個月 [K1]。"
    assert len(tokens) > 1
    outcome = events[-1]
    assert isinstance(outcome, TurnOutcome)
    assert outcome.answer == "保固 12 個月 [K1]。"
    assert [citation.chunk_id for citation in outcome.citations] == ["warranty"]


def test_lookup_product_matches_a_loosely_typed_model_number(clean_database: Engine) -> None:
    _add_product(clean_database, "AX-200", "耳機", 3290, 64)
    _add_product(clean_database, "AX-300 Pro", "耳機", 5990, 18)

    rows = json.loads(_lookup(clean_database, model_number="ax300pro"))

    assert rows == [
        {
            "型號": "AX-300 Pro",
            "名稱": "極光 AX-300 Pro",
            "類別": "耳機",
            "價格（新台幣）": 5990,
            "庫存": 18,
            "規格": {"充電": "33W 快充"},
        }
    ]


def test_lookup_product_filters_by_category_price_and_stock(clean_database: Engine) -> None:
    _add_product(clean_database, "AB-15 Go", "筆記型電腦", 17900, 47)
    _add_product(clean_database, "AB-14 Air", "筆記型電腦", 28900, 22)
    _add_product(clean_database, "AB-16 Game", "筆記型電腦", 54900, 0)
    _add_product(clean_database, "AX-50", "耳機", 990, 210)

    under_thirty_thousand = json.loads(
        _lookup(clean_database, category="筆記型電腦", max_price_twd=30000)
    )
    in_stock = json.loads(_lookup(clean_database, category="筆記型電腦", in_stock_only=True))

    assert [row["型號"] for row in under_thirty_thousand] == ["AB-15 Go", "AB-14 Air"]
    assert [row["型號"] for row in in_stock] == ["AB-15 Go", "AB-14 Air"]


def test_lookup_product_treats_wildcard_characters_as_text(clean_database: Engine) -> None:
    _add_product(clean_database, "AX-200", "耳機", 3290, 64)

    assert _lookup(clean_database, model_number="%") == "沒有符合條件的產品。"


def test_lookup_product_caps_the_rows_and_says_so(clean_database: Engine) -> None:
    for number in range(PRODUCT_ROW_LIMIT + 2):
        _add_product(clean_database, f"AC-{number}", "充電配件", 100 + number, 5)

    listing, note = _lookup(clean_database, category="充電配件").split("\n")

    assert len(json.loads(listing)) == PRODUCT_ROW_LIMIT
    assert (
        note
        == f"符合條件的共 {PRODUCT_ROW_LIMIT + 2} 筆，只列出價格最低的 {PRODUCT_ROW_LIMIT} 筆。"
    )


def test_prompt_version_changes_when_the_tool_descriptions_change(clean_database: Engine) -> None:
    before = prompt_version(_tools(clean_database).as_langchain_tools())
    _add_product(clean_database, "AX-200", "耳機", 3290, 64)
    after = prompt_version(_tools(clean_database).as_langchain_tools())

    assert before != after


def test_model_calls_carry_the_trace_metadata_read_at_request_time(
    clean_database: Engine,
) -> None:
    with clean_database.begin() as connection:
        connection.execute(update(IndexState).values(index_version=7))
    model = ScriptedChatModel(replies=[AIMessage("您好。")])
    agent = _agent(clean_database, model)

    agent.run(_turn("嗨", "thread-9"))

    expected = {
        "thread_id": "thread-9",
        "tenant_id": "aurora",
        "user_id": "user",
        "app_version": "test",
        "prompt_version": prompt_version(_tools(clean_database).as_langchain_tools()),
        "index_version": 7,
    }
    assert len(model.run_metadata) == 2
    for metadata in model.run_metadata:
        assert {key: metadata[key] for key in expected} == expected


@pytest.mark.skipif(LIVE_KEY is None, reason="DEEPINFRA_API_KEY is not set")
def test_live_model_looks_up_a_price_and_answers_in_traditional_chinese(
    clean_database: Engine,
) -> None:
    _add_product(clean_database, "AX-200", "耳機", 3290, 64)
    settings = Settings(_env_file=None)
    agent = Agent.build(
        settings=settings,
        engine=clean_database,
        model=make_chat_model(settings),
        tools=_tools(clean_database),
        checkpointer=InMemorySaver(),
        tracing=None,
    )

    outcome = agent.run(_turn("How much is the AX-200?"))

    assert ToolName.LOOKUP_PRODUCT in outcome.tools_called
    assert "3,290" in outcome.answer or "3290" in outcome.answer
    assert outcome.abstained is False
    assert sum("一" <= character <= "鿿" for character in outcome.answer) >= 4


def test_a_follow_up_turn_carries_what_earlier_turns_asked_and_retrieved() -> None:
    first_call = {"id": "call-1", "name": "lookup_product", "args": {"category": "耳機"}}
    messages = [
        HumanMessage("有沒有四千元以內的耳機？"),
        AIMessage("", tool_calls=[first_call]),
        ToolMessage("AX-50 990 元", tool_call_id="call-1", name="lookup_product"),
        AIMessage("有 AX-50。"),
        HumanMessage("介紹 AX-50"),
        AIMessage("AX-50 售價 990 元。"),
    ]

    outcome = turn_outcome(messages, abstained=False)

    assert outcome.tool_outputs == ()
    assert outcome.earlier_questions == ("有沒有四千元以內的耳機？",)
    assert [output.content for output in outcome.earlier_tool_outputs] == ["AX-50 990 元"]


def test_the_first_turn_of_a_conversation_has_no_earlier_context() -> None:
    outcome = turn_outcome([HumanMessage("你好"), AIMessage("您好。")], abstained=False)

    assert outcome.earlier_questions == ()
    assert outcome.earlier_tool_outputs == ()
