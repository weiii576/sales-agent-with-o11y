import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sales_core.agent.outcome import Passage, SearchRecord, ToolOutput, TurnOutcome
from sales_core.db.models import (
    CaseState,
    FailureType,
    JudgeVerdict,
    ReviewRequest,
    SourceType,
    TriggerKind,
    Turn,
)
from sales_core.feedback.flags import RecordedFlags
from sales_core.feedback.signals import (
    JudgedBy,
    Signal,
    SignalKey,
    escalated,
    rephrased,
    user_score,
    write_signals,
)
from sales_core.feedback.turns import TurnLog
from sales_core.fixes.metrics import loop_metrics
from sales_core.fixes.review_log import ReviewLog, apply_review
from sales_core.fixes.review_queue import ReviewQueueReader, Trigger
from sales_core.fixes.reviews import WrongAnswer
from sales_core.testing import RecordingFeedbackSink, VectorsByText, direction
from sqlalchemy import Engine, insert

START = datetime(2026, 12, 20, 2, 0, tzinfo=UTC)
WARRANTY_DOC = "kb/policies/warranty-earphones.md"
PASSAGE = Passage(
    marker="K1",
    chunk_id="warranty",
    doc_id=WARRANTY_DOC,
    source_type=SourceType.DOC,
    title="耳機類產品保固",
    score=0.93,
)
OUTCOME = TurnOutcome(
    answer="耳機保固 12 個月 [K1]。客服專線 0912-345-678。",
    citations=(),
    abstained=False,
    tools_called=(),
    searches=(SearchRecord(query="耳機保固", passages=(PASSAGE,)),),
    tool_outputs=(
        ToolOutput(
            tool="search_knowledge",
            arguments='{"query": "耳機保固"}',
            content="[K1]\n耳機類產品保固 12 個月。來信 help@example.com",
        ),
    ),
    earlier_questions=("我叫王小明，電話 0912-345-678",),
    earlier_tool_outputs=(
        ToolOutput(tool="lookup_product", arguments="{}", content='[{"型號": "AX-200"}]'),
    ),
)


def _turn(engine: Engine, message: str = "耳機保固多久？", **columns: Any) -> uuid.UUID:
    run_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            insert(Turn).values(
                run_id=run_id,
                thread_id=columns.pop("thread_id", str(uuid.uuid4())),
                message=message,
                outcome={
                    "answer": "保固 12 個月。",
                    "abstained": False,
                    "cited": [],
                    "retrieved": [],
                },
                **columns,
            )
        )
    return run_id


def _flag(engine: Engine, run_id: uuid.UUID, hours: float, reviewed: bool = False) -> None:
    at = START + timedelta(hours=hours)
    with engine.begin() as connection:
        connection.execute(
            insert(ReviewRequest).values(
                run_id=run_id, requested_at=at, reviewed_at=at if reviewed else None
            )
        )


def _judged(key: SignalKey, score: int, reason: str) -> Signal:
    return Signal(key, score, reason, JudgedBy("judge", "v1"))


def test_every_trigger_is_stored_with_the_reason_a_reviewer_reads(clean_database: Engine) -> None:
    forwarded = RecordingFeedbackSink()
    sink = RecordedFlags(clean_database, forwarded)
    run_id = _turn(clean_database)

    write_signals(sink, run_id, [user_score(0, "答錯了，打 0912-345-678 給我")])
    write_signals(sink, run_id, [rephrased()])
    write_signals(sink, run_id, [escalated()])
    write_signals(sink, run_id, [Signal(SignalKey.ABSTAINED, 1)])
    write_signals(
        sink,
        run_id,
        [
            _judged(SignalKey.CONTEXT_SUFFICIENCY, 1, "段落足夠。"),
            _judged(SignalKey.GROUNDEDNESS, 0, "24 個月沒有依據。"),
            _judged(SignalKey.ANSWER_RELEVANCE, 0, "回覆講的是退貨。"),
        ],
    )
    other = _turn(clean_database)
    write_signals(sink, other, [_judged(SignalKey.CONTEXT_SUFFICIENCY, 0, "段落沒有寫貨到付款。")])

    reader = ReviewQueueReader(clean_database)
    turn, other_turn = reader.turn(run_id), reader.turn(other)
    assert turn is not None and other_turn is not None
    assert turn.triggers == (
        Trigger(TriggerKind.THUMBS_DOWN, "答錯了，打 [電話已遮蔽] 給我"),
        Trigger(TriggerKind.REPHRASED, None),
        Trigger(TriggerKind.ESCALATED, None),
        Trigger(TriggerKind.ABSTAINED, None),
        Trigger(TriggerKind.UNGROUNDED, "24 個月沒有依據。"),
        Trigger(TriggerKind.IRRELEVANT, "回覆講的是退貨。"),
    )
    assert other_turn.triggers == (
        Trigger(TriggerKind.CONTEXT_INSUFFICIENT, "段落沒有寫貨到付款。"),
    )
    assert len(forwarded.for_run(run_id)) == 13


def test_thumbs_down_without_a_comment_keeps_the_comment_an_earlier_one_left(
    clean_database: Engine,
) -> None:
    sink = RecordedFlags(clean_database, RecordingFeedbackSink())
    run_id = _turn(clean_database)

    write_signals(sink, run_id, [user_score(0, "答非所問")])
    write_signals(sink, run_id, [user_score(0, None)])

    turn = ReviewQueueReader(clean_database).turn(run_id)
    assert turn is not None
    assert turn.triggers == (Trigger(TriggerKind.THUMBS_DOWN, "答非所問"),)


def test_pending_reviews_are_the_backlog_oldest_first(clean_database: Engine) -> None:
    newest, oldest, reviewed = (_turn(clean_database) for _ in range(3))
    _flag(clean_database, newest, hours=5)
    _flag(clean_database, oldest, hours=1)
    _flag(clean_database, reviewed, hours=3, reviewed=True)
    without_a_turn = uuid.uuid4()
    _flag(clean_database, without_a_turn, hours=4)

    reader = ReviewQueueReader(clean_database)
    pending = reader.pending()

    assert [item.run_id for item in pending] == [oldest, without_a_turn, newest]
    assert len(pending) == loop_metrics(clean_database).review_backlog
    assert (pending[0].message, pending[0].answer) == ("耳機保固多久？", "保固 12 個月。")
    assert (pending[1].message, pending[1].answer) == (None, None)
    assert reader.next_pending() == oldest


def test_closed_turn_keeps_what_the_answer_was_based_on_with_contact_details_masked(
    clean_database: Engine,
) -> None:
    log = TurnLog(clean_database, VectorsByText({}, default=direction(1.0)), 0.87)
    run_id, thread_id = uuid.uuid4(), str(uuid.uuid4())
    earlier = _turn(clean_database, "我叫王小明，電話 0912-345-678", thread_id=thread_id)
    log.open(run_id, thread_id, "耳機保固多久？寄到 wang@example.com")
    log.close(run_id, OUTCOME)

    turn = ReviewQueueReader(clean_database).turn(run_id)

    assert turn is not None and turn.evidence is not None and turn.record is not None
    assert turn.message == "耳機保固多久？寄到 [email 已遮蔽]"
    assert turn.earlier_messages == ("我叫王小明，電話 [電話已遮蔽]",)
    assert turn.record.answer == "耳機保固 12 個月 [K1]。客服專線 [電話已遮蔽]。"
    assert turn.evidence.tool_outputs[0].content == (
        "[K1]\n耳機類產品保固 12 個月。來信 [email 已遮蔽]"
    )
    assert turn.evidence.earlier_questions == ("我叫王小明，電話 [電話已遮蔽]",)
    assert turn.evidence.earlier_tool_outputs[0].tool == "lookup_product"
    assert turn.evidence.passages == (PASSAGE,)
    assert (turn.flagged_at, turn.waits_for_review, turn.reviews) == (None, False, ())
    assert ReviewQueueReader(clean_database).turn(earlier) is not None


def test_turn_under_review_carries_its_verdicts_reviews_and_case(clean_database: Engine) -> None:
    run_id = _turn(clean_database)
    _flag(clean_database, run_id, hours=1)
    with clean_database.begin() as connection:
        connection.execute(
            insert(JudgeVerdict),
            [
                {
                    "run_id": run_id,
                    "judge": judge,
                    "passed": passed,
                    "reason": reason,
                    "judge_model": "judge",
                    "prompt_version": "v1",
                }
                for judge, passed, reason in (
                    ("answer_relevance", True, "有回答問題。"),
                    ("context_sufficiency", False, "段落沒有寫。"),
                    ("groundedness", True, "有依據。"),
                )
            ],
        )
    log = ReviewLog(clean_database)
    log.record_admin(run_id, None, "weiii576")
    wrong = log.record_admin(
        run_id, WrongAnswer(FailureType.GENERATION_ERROR, None, None), "weiii576"
    )
    apply_review(clean_database, wrong, None)

    turn = ReviewQueueReader(clean_database).turn(run_id)

    assert turn is not None
    assert [opinion.judge for opinion in turn.opinions] == [
        SignalKey.CONTEXT_SUFFICIENCY,
        SignalKey.GROUNDEDNESS,
        SignalKey.ANSWER_RELEVANCE,
    ]
    assert (turn.opinions[0].passed, turn.opinions[0].reason) == (False, "段落沒有寫。")
    assert [review.finding is None for review in turn.reviews] == [False, True]
    assert (turn.case_state, turn.waits_for_review) == (CaseState.CONFIRMED, False)
    assert ReviewQueueReader(clean_database).turn(uuid.uuid4()) is None


def test_spot_check_offers_only_a_finished_turn_nobody_flagged_or_reviewed(
    clean_database: Engine,
) -> None:
    reader = ReviewQueueReader(clean_database)
    assert reader.spot_check_candidate() is None

    flagged, reviewed_flag, reviewed, eligible = (_turn(clean_database) for _ in range(4))
    _flag(clean_database, flagged, hours=1)
    _flag(clean_database, reviewed_flag, hours=1, reviewed=True)
    ReviewLog(clean_database).record_admin(reviewed, None, "weiii576")
    with clean_database.begin() as connection:
        connection.execute(
            insert(Turn).values(run_id=uuid.uuid4(), thread_id="open", message="還沒回答完")
        )

    assert {reader.spot_check_candidate() for _ in range(40)} == {eligible}

    spot_check = ReviewLog(clean_database).record_admin(eligible, None, "weiii576")

    assert spot_check.spot_check is True
    assert reader.spot_check_candidate() is None


def test_spot_check_draws_among_the_recent_eligible_turns(clean_database: Engine) -> None:
    eligible = {_turn(clean_database) for _ in range(3)}
    reader = ReviewQueueReader(clean_database)

    assert {reader.spot_check_candidate() for _ in range(60)} == eligible
