import json
from pathlib import Path

import pytest
from sales_sim.sse import (
    ChatProtocolError,
    Error,
    Final,
    SseDecoder,
    SseMessage,
    Started,
    parse_chat_event,
)

FIXTURES = sorted((Path(__file__).resolve().parents[2] / "contracts" / "chat-sse").glob("*.sse"))


def _decoded(body: bytes, size: int) -> list[SseMessage]:
    decoder = SseDecoder()
    return [
        message
        for start in range(0, len(body), size)
        for message in decoder.feed(body[start : start + size])
    ]


def test_the_shared_fixtures_are_present() -> None:
    assert {fixture.stem for fixture in FIXTURES} >= {"knowledge", "abstained", "error"}


@pytest.mark.parametrize("fixture", FIXTURES, ids=lambda fixture: fixture.stem)
@pytest.mark.parametrize("size", [1, 3, 7, 4096])
def test_recorded_stream_decodes_the_same_however_it_is_cut(fixture: Path, size: int) -> None:
    body = fixture.read_bytes()
    blocks = [block for block in body.decode().split("\n\n") if block.strip()]

    messages = _decoded(body, size)

    assert len(messages) == len(blocks)
    assert [message.event for message in messages] == [
        block.splitlines()[0].removeprefix("event: ") for block in blocks
    ]
    assert [json.loads(message.data) for message in messages] == [
        json.loads(block.splitlines()[1].removeprefix("data: ")) for block in blocks
    ]


@pytest.mark.parametrize("fixture", FIXTURES, ids=lambda fixture: fixture.stem)
def test_every_recorded_event_matches_the_chat_contract(fixture: Path) -> None:
    events = [parse_chat_event(message) for message in _decoded(fixture.read_bytes(), 11)]

    assert isinstance(events[0], Started)
    assert isinstance(events[-1], Error if fixture.stem == "error" else Final)


def test_recorded_knowledge_answer_carries_its_citation_and_abstention() -> None:
    fixture = next(fixture for fixture in FIXTURES if fixture.stem == "knowledge")
    final = parse_chat_event(_decoded(fixture.read_bytes(), 2)[-1])

    assert isinstance(final, Final)
    assert final.abstained is False
    assert [citation.doc_id for citation in final.citations] == [
        "kb/policies/warranty-earphones.md"
    ]


def test_carriage_returns_comments_and_many_data_lines_follow_the_sse_rules() -> None:
    body = b': keep-alive\r\n\r\nevent: token\r\ndata: {"text":\r\ndata: "a"}\r\n\r\ndata: 1\n\n'

    assert _decoded(body, 1) == [
        SseMessage("token", '{"text":\n"a"}'),
        SseMessage("message", "1"),
    ]


def test_an_event_cut_off_before_its_blank_line_is_not_delivered() -> None:
    assert _decoded(b'event: final\ndata: {"answer":"x"}\n', 4) == []


@pytest.mark.parametrize(
    "message",
    [
        SseMessage("final", "not json"),
        SseMessage("final", "[1]"),
        SseMessage("final", '{"answer":"x"}'),
        SseMessage("started", '{"run_id":"nope","thread_id":"nope"}'),
        SseMessage("resumed", "{}"),
    ],
)
def test_event_outside_the_contract_is_refused(message: SseMessage) -> None:
    with pytest.raises(ChatProtocolError):
        parse_chat_event(message)
