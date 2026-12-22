import json
from pathlib import Path

import yaml
from agent_eval import AgentCase, Baseline, CaseResult, build_baseline, live_expectations
from agent_eval import failures as case_failures
from agent_eval import regressions as agent_regressions
from planted import ContentError, PlantedFailures, load_planted
from retrieval_eval import GoldenExample, Score, load_examples, split_by_pin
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


def _regression_file(directory: Path, example_id: str, expected_doc_ids: list[str]) -> None:
    directory.mkdir(exist_ok=True)
    example = {
        "id": example_id,
        "question": "耳機類產品的保固期限是多久？",
        "expected_doc_ids": expected_doc_ids,
        "answer": "耳機類產品保固 18 個月。",
        "should_abstain": False,
        "failure_type": "B",
        "source_trace_id": "01a29dd2-18fa-77fc-ba19-f9862fa60fac",
    }
    (directory / f"{example_id}.yaml").write_text(
        yaml.safe_dump(example, allow_unicode=True), encoding="utf-8"
    )


def test_regression_examples_with_an_expected_document_join_the_golden_questions(
    tmp_path: Path,
) -> None:
    golden = tmp_path / "golden.yaml"
    golden.write_text(
        "- {id: G01, question: 耳機保固多久？, expected_doc_ids: [kb/warranty.md]}\n", "utf-8"
    )
    _regression_file(tmp_path / "regression", "R-1", ["kb/warranty.md"])
    _regression_file(tmp_path / "regression", "R-2", [])

    examples = load_examples(golden, tmp_path / "regression")

    assert [example.id for example in examples] == ["G01", "R-1"]


def test_example_the_baseline_has_not_pinned_waits_outside_the_gate() -> None:
    examples = [
        GoldenExample(id=example_id, question="q", expected_doc_ids=["kb/a.md"])
        for example_id in ("G01", "G02", "R-new")
    ]

    gated, waiting = split_by_pin(examples, ["G01", "G02", "R-deleted"])

    assert [example.id for example in gated] == ["G01", "G02"]
    assert [example.id for example in waiting] == ["R-new"]


def test_retrieval_baseline_pins_exactly_the_examples_it_scored() -> None:
    baseline = json.loads((EVALS / "retrieval_baseline.json").read_text("utf-8"))
    example_ids = {example.id for example in load_examples()}

    assert baseline["questions"] == len(baseline["pinned"])
    assert set(baseline["pinned"]) <= example_ids


def test_agent_cases_name_only_planted_failures_that_exist() -> None:
    cases = [
        AgentCase.model_validate(item)
        for item in yaml.safe_load((EVALS / "agent_cases.yaml").read_text("utf-8"))
    ]
    named = {case.planted for case in cases if case.planted}

    assert named and named <= set(load_planted().ids)


def test_fixed_planted_error_no_longer_requires_the_wrong_value_in_the_answer(
    tmp_path: Path,
) -> None:
    planted = PlantedFailures(
        content_errors=[
            ContentError(
                id="B01",
                doc_id="kb/warranty.md",
                question="耳機保固多久？",
                kb_says="耳機類產品保固 12 個月",
                truth="耳機類產品保固 18 個月。",
            )
        ],
        knowledge_gaps=[],
    )
    case = AgentCase(
        id="kb-G02",
        turns=["耳機保固多久？"],
        abstained=False,
        answer_mentions=[["12"]],
        planted="B01",
    )
    document = tmp_path / "kb" / "warranty.md"
    document.parent.mkdir()
    fixed_answer = _outcome("耳機類產品保固 18 個月。")

    document.write_text("# 保固\n\n耳機類產品保固 12 個月。\n", encoding="utf-8")
    still_wrong = live_expectations(case, planted, tmp_path)
    assert case_failures(still_wrong, fixed_answer) == ("answer mentions none of ['12']",)

    document.write_text("# 保固\n\n耳機類產品保固 18 個月。\n", encoding="utf-8")
    assert case_failures(live_expectations(case, planted, tmp_path), fixed_answer) == ()


def test_planted_gap_answered_from_an_approved_answer_need_not_abstain() -> None:
    gap = AgentCase(id="gap-A03", turns=["可以貨到付款嗎？"], abstained=True, planted="A03")
    other = AgentCase(id="follow-up", turns=["可以貨到付款嗎？"], abstained=True)
    answered = _outcome(
        "一萬元以下可以貨到付款 [K1]。",
        citations=(Citation("K1", "c1", "qa/0d3f6a1e-2b7c-4c55-9b0e-2f6f0a4f8e11", "問答"),),
    )

    assert case_failures(gap, answered) == ()
    assert case_failures(gap, _outcome("一萬元以下可以貨到付款。")) == (
        "abstained is False, expected True",
    )
    assert case_failures(other, answered) == ("abstained is False, expected True",)
