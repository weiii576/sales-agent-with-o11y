from pathlib import Path

import yaml
from agent_eval import AgentCase, Baseline, CaseResult, build_baseline
from agent_eval import failures as case_failures
from agent_eval import regressions as agent_regressions
from retrieval_eval import Score
from retrieval_eval import regressions as retrieval_regressions
from sales_core.agent.outcome import Citation, ToolName, TurnOutcome

EVALS = Path(__file__).resolve().parents[1] / "evals"
RETRIEVAL_BASELINE = {"hits_at_top": 82, "hits_in_results": 83, "missed": ["G64"]}


def _score(hits_at_top: int, hits_in_results: int, missed: list[str]) -> Score:
    return Score(
        variant="vector+rerank",
        questions=84,
        hits_at_top=hits_at_top,
        hits_in_results=hits_in_results,
        hits_in_candidates=84,
        mean_reciprocal_rank=0.98,
        median_seconds=0.7,
        missed=missed,
    )


def _results(*failed: str, errored: tuple[str, ...] = ()) -> list[CaseResult]:
    return [
        CaseResult(
            case_id,
            ("wrong",) if case_id in failed else (),
            "TimeoutError" if case_id in errored else None,
        )
        for case_id in ("a", "b", "c", "d", "e")
    ]


def _outcome(
    answer: str,
    *,
    abstained: bool = False,
    tools_called: tuple[ToolName, ...] = (),
    citations: tuple[Citation, ...] = (),
) -> TurnOutcome:
    return TurnOutcome(
        answer=answer,
        citations=citations,
        abstained=abstained,
        tools_called=tools_called,
        searches=(),
        tool_outputs=(),
    )


AGENT_BASELINE = build_baseline([_results(), _results("e"), _results("e")])


def test_same_retrieval_result_as_the_baseline_passes() -> None:
    assert retrieval_regressions(RETRIEVAL_BASELINE, _score(82, 83, ["G64"])) == []


def test_fewer_retrieval_hits_fail() -> None:
    found = retrieval_regressions(RETRIEVAL_BASELINE, _score(81, 82, ["G64", "G10"]))

    assert found[:2] == ["top 5 fell from 83 to 82", "top 1 fell from 82 to 81"]


def test_newly_missed_question_fails_even_when_the_total_is_unchanged() -> None:
    found = retrieval_regressions(RETRIEVAL_BASELINE, _score(82, 83, ["G10"]))

    assert found == ["questions the baseline found in the top 5 are now missed: ['G10']"]


def test_agent_baseline_allows_one_failure_below_the_worst_observed_run() -> None:
    assert AGENT_BASELINE.passed_per_run == [5, 4, 4]
    assert AGENT_BASELINE.minimum_passed == 3
    assert AGENT_BASELINE.always_passed == ["a", "b", "c", "d"]
    assert AGENT_BASELINE.sometimes_failed == {"e": 2}


def test_agent_run_within_the_observed_noise_passes() -> None:
    assert agent_regressions(AGENT_BASELINE, _results("e")) == []
    assert agent_regressions(AGENT_BASELINE, _results("a", "e")) == []


def test_agent_run_below_the_minimum_fails() -> None:
    found = agent_regressions(AGENT_BASELINE, _results("a", "b", "e"))

    assert "passed 2, the baseline minimum is 3" in found


def test_two_cases_that_always_passed_failing_together_fail() -> None:
    found = agent_regressions(AGENT_BASELINE, _results("a", "b"))

    assert found == ["cases the baseline always passed now fail: ['a', 'b']"]


def test_case_that_could_not_run_fails_as_an_error_not_a_wrong_answer() -> None:
    found = agent_regressions(AGENT_BASELINE, _results(errored=("c",)))

    assert found == ["cases could not run: ['c']"]


def test_baseline_file_matches_the_case_file() -> None:
    baseline = Baseline.model_validate_json((EVALS / "agent_baseline.json").read_text("utf-8"))
    cases = [
        AgentCase.model_validate(item)
        for item in yaml.safe_load((EVALS / "agent_cases.yaml").read_text("utf-8"))
    ]

    assert baseline.cases == len(cases)
    assert set(baseline.always_passed) | set(baseline.sometimes_failed) == {c.id for c in cases}


def test_case_checks_report_each_unmet_expectation() -> None:
    case = AgentCase(
        id="x",
        turns=["耳機保固多久？"],
        tools=[ToolName.SEARCH_KNOWLEDGE],
        forbidden_tools=[ToolName.CREATE_LEAD],
        abstained=False,
        cited_docs_any=["kb/policies/warranty-earphones.md"],
        answer_mentions=[["12"]],
        answer_excludes_pattern="終身保固",
    )
    good = _outcome(
        "耳機保固 12 個月 [K1]。",
        tools_called=(ToolName.SEARCH_KNOWLEDGE,),
        citations=(Citation("K1", "c1", "kb/policies/warranty-earphones.md", "耳機保固"),),
    )
    bad = _outcome(
        "Lifetime warranty，終身保固。", abstained=True, tools_called=(ToolName.CREATE_LEAD,)
    )

    assert case_failures(case, good) == ()
    assert case_failures(case, bad) == (
        "did not call search_knowledge",
        "called create_lead",
        "abstained is True, expected False",
        "cited [], expected one of ['kb/policies/warranty-earphones.md']",
        "answer mentions none of ['12']",
        "answer matches the excluded pattern 終身保固",
        "answer is not mostly Chinese",
    )


def test_short_product_answer_full_of_model_numbers_counts_as_chinese() -> None:
    case = AgentCase(id="x", turns=["AP-7 Pro 的電池多大"])

    assert case_failures(case, _outcome("AP-7 Pro 的電池容量是 5200mAh。")) == ()
