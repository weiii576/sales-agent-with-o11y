import uuid

import httpx
import pytest
from sales_sim.api import Answered, ApiError, ChatApi, Failed, Pacer
from sales_sim.testing import NO_ANSWER, WRONG_SHIPPING, FakeApi, FakeClock, Reply


def _api(fake: FakeApi, clock: FakeClock, per_minute: int = 15) -> ChatApi:
    client = httpx.Client(base_url="http://api.test", transport=fake.transport())
    return ChatApi(client, Pacer(per_minute, clock, clock.sleep), clock.sleep)


def test_chat_turn_returns_what_a_browser_would_show() -> None:
    fake = FakeApi(replies={"買多少錢可以免運？": WRONG_SHIPPING})
    thread_id = uuid.uuid4()

    outcome = _api(fake, FakeClock()).chat("買多少錢可以免運？", "sim-1-01", thread_id)

    assert outcome == Answered(
        run_id=fake.run_ids[0],
        thread_id=thread_id,
        answer="單筆訂單滿新台幣 1,000 元免運費 [K1]。",
        abstained=False,
        cited_doc_ids=("kb/policies/shipping.md",),
        tools=("search_knowledge",),
    )
    assert fake.chats == [
        {"message": "買多少錢可以免運？", "client_id": "sim-1-01", "thread_id": str(thread_id)}
    ]


def test_first_turn_sends_no_thread_and_reports_the_one_the_api_made() -> None:
    fake = FakeApi(default=NO_ANSWER)

    outcome = _api(fake, FakeClock()).chat("可以貨到付款嗎？", "sim-1-02", None)

    assert "thread_id" not in fake.chats[0]
    assert isinstance(outcome, Answered) and outcome.abstained
    assert isinstance(outcome.thread_id, uuid.UUID)


def test_error_event_ends_the_turn_as_failed_with_its_run_id() -> None:
    fake = FakeApi(default=Reply("", fails=True))

    outcome = _api(fake, FakeClock()).chat("耳機保固多久？", "sim-1-03", None)

    assert isinstance(outcome, Failed)
    assert outcome.run_id == fake.run_ids[0]
    assert "error event" in outcome.reason


def test_sixteenth_request_waits_until_the_first_is_a_minute_old() -> None:
    clock = FakeClock()
    fake = FakeApi(on_chat=lambda: clock.sleep(1))
    api = _api(fake, clock, per_minute=15)
    clock.slept.clear()

    for _ in range(16):
        api.chat("耳機保固多久？", "sim-1-01", None)
        clock.now += 1

    pacing_waits = [waited for waited in clock.slept if waited != 1]
    assert pacing_waits == [pytest.approx(30.0)]
    assert api.pacer.busiest_minute == 15
    assert api.counts.rate_limited == 0


def test_pacer_keeps_every_minute_under_the_limit_over_a_long_run() -> None:
    clock = FakeClock()
    api = _api(FakeApi(), clock, per_minute=4)

    for _ in range(25):
        api.chat("耳機保固多久？", "sim-1-01", None)
        clock.now += 0.5

    sent = api.pacer.history
    assert all(later - earlier >= 60 for earlier, later in zip(sent, sent[4:], strict=False))
    assert api.pacer.busiest_minute == 4


def test_http_429_waits_for_the_retry_hint_then_asks_again() -> None:
    clock = FakeClock()
    fake = FakeApi(rate_limits=["7", None])
    api = _api(fake, clock)

    outcome = api.chat("耳機保固多久？", "sim-1-01", None)

    assert isinstance(outcome, Answered)
    assert clock.slept == [7.0, 60.0]
    assert api.counts.rate_limited == 2
    assert api.counts.waited_for_rate_limit_seconds == 67.0
    assert api.counts.chat_requests == 3
    assert len(fake.chats) == 1


def test_api_that_keeps_answering_429_stops_the_run() -> None:
    clock = FakeClock()
    api = _api(FakeApi(rate_limits=["1"] * 10), clock)

    with pytest.raises(ApiError, match="429"):
        api.chat("耳機保固多久？", "sim-1-01", None)

    assert clock.slept == [1.0, 1.0, 1.0, 1.0]


def test_unexpected_status_stops_the_run() -> None:
    client = httpx.Client(
        base_url="http://api.test",
        transport=httpx.MockTransport(lambda request: httpx.Response(503)),
    )
    clock = FakeClock()

    with pytest.raises(ApiError, match="503"):
        ChatApi(client, Pacer(15, clock, clock.sleep), clock.sleep).chat("嗨", "sim-1-01", None)


def test_reaction_reports_whether_the_api_took_it() -> None:
    fake = FakeApi()
    api = _api(fake, FakeClock())
    run_id = uuid.uuid4()

    assert api.thumbs(run_id, 0, "答案好像不對") is True
    assert api.escalate(run_id) is True
    assert fake.feedback == [{"run_id": str(run_id), "score": 0, "comment": "答案好像不對"}]
    assert fake.escalations == [run_id]

    refusing = httpx.Client(
        base_url="http://api.test",
        transport=httpx.MockTransport(lambda request: httpx.Response(404)),
    )
    clock = FakeClock()
    refused = ChatApi(refusing, Pacer(15, clock, clock.sleep), clock.sleep)
    assert refused.thumbs(run_id, 1, None) is False
