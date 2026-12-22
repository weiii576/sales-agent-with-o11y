import pytest
from sales_core.agent.outcome import ToolOutput
from sales_core.feedback.signals import JudgedBy, SignalKey
from sales_core.judging.judges import (
    JUDGES,
    NO_TOOL_OUTPUT,
    JudgedTurn,
    JudgeOutputError,
    judge_turn,
    parse_judge_output,
)
from sales_core.testing import PASS, ScriptedJudgeModel, fail

QUESTION = "耳機保固多久？"
PASSAGE = "[K1]\n耳機類產品保固 12 個月。"
ANSWER = "耳機保固 12 個月 [K1]。"
TURN = JudgedTurn(
    question=QUESTION,
    tool_outputs=(
        ToolOutput(
            tool="search_knowledge", arguments='{"query": "耳機的保固期限"}', content=PASSAGE
        ),
    ),
    answer=ANSWER,
)
BY_KEY = {judge.key: judge for judge in JUDGES}


def _prompt_seen_by(key: SignalKey, turn: JudgedTurn = TURN) -> str:
    model = ScriptedJudgeModel()
    judge_turn(model, BY_KEY[key], turn)
    return model.user_prompts[key]


def test_there_is_one_judge_for_each_of_the_three_keys() -> None:
    assert [judge.key for judge in JUDGES] == [
        SignalKey.CONTEXT_SUFFICIENCY,
        SignalKey.GROUNDEDNESS,
        SignalKey.ANSWER_RELEVANCE,
    ]


def test_context_sufficiency_sees_the_question_and_context_but_not_the_answer() -> None:
    prompt = _prompt_seen_by(SignalKey.CONTEXT_SUFFICIENCY)

    assert QUESTION in prompt
    assert PASSAGE in prompt
    assert ANSWER not in prompt


def test_groundedness_sees_the_context_and_answer_but_not_the_question() -> None:
    prompt = _prompt_seen_by(SignalKey.GROUNDEDNESS)

    assert PASSAGE in prompt
    assert ANSWER in prompt
    assert QUESTION not in prompt


def test_answer_relevance_sees_the_question_and_answer_but_not_the_context() -> None:
    prompt = _prompt_seen_by(SignalKey.ANSWER_RELEVANCE)

    assert QUESTION in prompt
    assert ANSWER in prompt
    assert PASSAGE not in prompt


def test_judges_see_what_each_tool_was_asked() -> None:
    assert '{"query": "耳機的保固期限"}' in _prompt_seen_by(SignalKey.CONTEXT_SUFFICIENCY)


def test_turn_without_a_tool_call_tells_the_judge_there_is_no_context() -> None:
    greeting = JudgedTurn(question="你好", tool_outputs=(), answer="您好，請問需要什麼協助？")

    assert NO_TOOL_OUTPUT in _prompt_seen_by(SignalKey.CONTEXT_SUFFICIENCY, greeting)
    assert NO_TOOL_OUTPUT in _prompt_seen_by(SignalKey.GROUNDEDNESS, greeting)


def test_verdict_records_the_outcome_reason_model_and_prompt_version() -> None:
    judge = BY_KEY[SignalKey.GROUNDEDNESS]

    verdict = judge_turn(ScriptedJudgeModel(groundedness=fail("24 個月沒有依據。")), judge, TURN)

    assert verdict.key is SignalKey.GROUNDEDNESS
    assert verdict.passed is False
    assert verdict.reason == "24 個月沒有依據。"
    assert verdict.judged_by == JudgedBy("scripted-judge", judge.prompt_version)
    assert verdict.as_signal().score == 0


def test_each_judge_has_its_own_prompt_version() -> None:
    assert len({judge.prompt_version for judge in JUDGES}) == 3


def test_passing_output_is_parsed() -> None:
    assert parse_judge_output(PASS) == (True, "符合條件。")


def test_output_wrapped_in_a_code_fence_is_parsed() -> None:
    fenced = '```json\n{\n  "reason": "回覆講的是退貨。",\n  "verdict": "fail"\n}\n```'

    assert parse_judge_output(fenced) == (False, "回覆講的是退貨。")


def test_reason_written_with_simplified_characters_is_stored_in_traditional() -> None:
    assert parse_judge_output('{"reason": "段落和问题无关。", "verdict": "fail"}') == (
        False,
        "段落和問題無關。",
    )


def test_text_after_the_verdict_is_an_error() -> None:
    echoed = (
        '{"reason": "回覆講的是登機規定。", "verdict": "fail"}\n\n'
        '# 輸出\n{"reason": "一句", "verdict": "pass"}'
    )

    with pytest.raises(JudgeOutputError):
        parse_judge_output(echoed)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "通過",
        '{"reason": "沒有結論"}',
        '{"reason": "分數制", "verdict": 7}',
        '{"reason": "不明", "verdict": "maybe"}',
        '{"reason": "", "verdict": "pass"}',
        '{"verdict": "pass"}',
        '{"reason": "截斷", "verdict": "pa',
    ],
)
def test_malformed_output_is_an_error_not_a_pass(text: str) -> None:
    with pytest.raises(JudgeOutputError):
        parse_judge_output(text)
