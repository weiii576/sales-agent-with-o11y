import uuid

from sales_core.db.models import Turn
from sales_core.feedback.turns import TurnLog
from sales_core.testing import VectorsByText, direction
from sqlalchemy import Engine, select

VECTORS = {
    "可以貨到付款嗎？": direction(1.0, 0.0),
    "我想要貨到付款可以嗎": direction(0.95, 0.1),
    "下單後幾天會到": direction(0.0, 1.0),
}


def _log(engine: Engine) -> TurnLog:
    return TurnLog(engine, VectorsByText(VECTORS, default=direction(0.0, 0.0, 1.0)), 0.87)


def _record(log: TurnLog, thread_id: str, message: str) -> tuple[uuid.UUID, uuid.UUID | None]:
    run_id = uuid.uuid4()
    log.open(run_id, thread_id, message)
    return run_id, log.rephrased_turn(run_id)


def test_question_asked_again_in_other_words_points_at_the_previous_turn(
    clean_database: Engine,
) -> None:
    log = _log(clean_database)

    first_run, first_verdict = _record(log, "thread-1", "可以貨到付款嗎？")
    _, second_verdict = _record(log, "thread-1", "我想要貨到付款可以嗎")

    assert first_verdict is None
    assert second_verdict == first_run


def test_different_question_is_not_a_rephrase(clean_database: Engine) -> None:
    log = _log(clean_database)

    _record(log, "thread-1", "可以貨到付款嗎？")
    _, verdict = _record(log, "thread-1", "下單後幾天會到")

    assert verdict is None


def test_same_question_in_another_thread_is_not_a_rephrase(clean_database: Engine) -> None:
    log = _log(clean_database)

    _record(log, "thread-1", "可以貨到付款嗎？")
    _, verdict = _record(log, "thread-2", "我想要貨到付款可以嗎")

    assert verdict is None


def test_only_the_turn_right_before_is_compared(clean_database: Engine) -> None:
    log = _log(clean_database)

    _record(log, "thread-1", "可以貨到付款嗎？")
    _record(log, "thread-1", "下單後幾天會到")
    _, verdict = _record(log, "thread-1", "我想要貨到付款可以嗎")

    assert verdict is None


def test_previous_turn_that_was_never_embedded_is_not_a_rephrase(clean_database: Engine) -> None:
    log = _log(clean_database)
    log.open(uuid.uuid4(), "thread-1", "可以貨到付款嗎？")

    _, verdict = _record(log, "thread-1", "我想要貨到付款可以嗎")

    assert verdict is None


def test_turn_is_stored_with_its_message_and_embedding(clean_database: Engine) -> None:
    log = _log(clean_database)

    run_id, _ = _record(log, "thread-1", "可以貨到付款嗎？")

    with clean_database.connect() as connection:
        stored = connection.execute(
            select(Turn.thread_id, Turn.message, Turn.embedding).where(Turn.run_id == run_id)
        ).one()
    assert (stored.thread_id, stored.message) == ("thread-1", "可以貨到付款嗎？")
    assert list(stored.embedding[:2]) == [1.0, 0.0]
    assert log.exists(run_id)
    assert not log.exists(uuid.uuid4())


def test_opening_the_same_run_twice_keeps_one_turn(clean_database: Engine) -> None:
    log = _log(clean_database)
    run_id = uuid.uuid4()

    log.open(run_id, "thread-1", "可以貨到付款嗎？")
    log.open(run_id, "thread-1", "可以貨到付款嗎？")

    with clean_database.connect() as connection:
        assert len(connection.execute(select(Turn.run_id)).all()) == 1
