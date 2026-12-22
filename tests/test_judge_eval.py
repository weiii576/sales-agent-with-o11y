from collections import Counter
from pathlib import Path

import yaml
from judge_eval import (
    BASELINE as BASELINE_PATH,
)
from judge_eval import (
    Baseline,
    Judgment,
    agreement,
    below_threshold,
    build_baseline,
    judge_case,
    load_cases,
    regressions,
    run_once,
    stale,
    suspects,
)
from sales_core.feedback.signals import SignalKey
from sales_core.judging.judges import JUDGES
from sales_core.testing import ScriptedJudgeModel, fail

PLANTED = Path(__file__).resolve().parents[1] / "sim" / "planted_failures.yaml"
CASE_FILE = load_cases()
KEYS = [judge.key for judge in JUDGES]


def _judgment(case_id: str, key: SignalKey, expected: bool, judged: bool | None) -> Judgment:
    return Judgment(case_id, key, expected, judged, "理由", 0.001, 1.0)


def _run(*disagreeing: str, errored: tuple[str, ...] = ()) -> list[Judgment]:
    judgments = []
    for case_id in ("a", "b", "c", "d", "e", "f", "g", "h", "i", "j"):
        for key in KEYS:
            name = f"{case_id}:{key}"
            judged = None if name in errored else name not in disagreeing
            judgments.append(_judgment(case_id, key, True, judged))
    return judgments


BASELINE = build_baseline("judge-a", [_run(), _run("e:groundedness"), _run("e:groundedness")])


def test_case_file_has_both_outcomes_for_every_judge_in_both_splits() -> None:
    for split in ("dev", "heldout"):
        for key in KEYS:
            labels = Counter(
                case.expect[key]
                for case in CASE_FILE.cases
                if case.split == split and key in case.expect
            )
            assert labels["pass"] >= 3 and labels["fail"] >= 3, (split, key, labels)


def test_case_ids_are_unique_and_every_context_exists() -> None:
    ids = [case.id for case in CASE_FILE.cases]

    assert len(ids) == len(set(ids))
    assert {case.context for case in CASE_FILE.cases} <= {*CASE_FILE.contexts, "none"}


def test_every_planted_knowledge_gap_question_is_a_case() -> None:
    planted = yaml.safe_load(PLANTED.read_text(encoding="utf-8"))
    questions = {case.question for case in CASE_FILE.cases}

    assert {gap["question"] for gap in planted["knowledge_gaps"]} <= questions


def test_judge_that_agrees_with_every_label_scores_full_agreement() -> None:
    case = next(case for case in CASE_FILE.cases if case.id == "J22")
    turn = CASE_FILE.turn(case)
    model = ScriptedJudgeModel(groundedness=fail("18 個月沒有依據。"))

    judgments = [judge_case(model, judge, case, turn) for judge in JUDGES]

    assert [judgment.agreed for judgment in judgments] == [True, True, True]


def test_judge_that_passes_everything_is_counted_as_false_passes() -> None:
    judgments = run_once(ScriptedJudgeModel(), CASE_FILE, "heldout")

    expected_fails = sum(not judgment.expected_pass for judgment in judgments)
    assert expected_fails > 20
    assert sum(judgment.false_pass for judgment in judgments) == expected_fails
    assert sum(judgment.false_fail for judgment in judgments) == 0
    assert agreement(judgments) < 0.8


def test_malformed_judge_output_is_an_error_and_not_an_agreement() -> None:
    case = next(case for case in CASE_FILE.cases if case.id == "J15")
    judge = JUDGES[0]

    judgment = judge_case(
        ScriptedJudgeModel(context_sufficiency="通過"), judge, case, CASE_FILE.turn(case)
    )

    assert judgment.errored
    assert not judgment.agreed


def test_case_only_reaches_the_judges_it_labels() -> None:
    model = ScriptedJudgeModel()

    judgments = run_once(model, CASE_FILE, "heldout")

    unlabeled = {judgment.name for judgment in judgments} & {"J54:context_sufficiency"}
    assert unlabeled == set()
    assert "J54:groundedness" in {judgment.name for judgment in judgments}


def test_baseline_records_which_judgments_always_agreed() -> None:
    assert BASELINE.judgments == 30
    assert BASELINE.minimum_agreement == 29 / 30
    assert BASELINE.sometimes_disagreed == {"e:groundedness": 2}
    assert "e:groundedness" not in BASELINE.always_agreed
    assert len(BASELINE.always_agreed) == 29


def test_run_like_the_baseline_passes_the_gate() -> None:
    assert regressions(BASELINE, 0.9, _run("e:groundedness"), {}) == []


def test_single_stable_judgment_that_turns_wrong_fails_the_gate() -> None:
    run = _run("a:answer_relevance")
    [suspect] = suspects(BASELINE, run)
    still_wrong = {suspect.name: [suspect, suspect]}

    found = regressions(BASELINE, 0.9, run, still_wrong)

    assert found == [
        "a:answer_relevance always agreed in the baseline and now disagrees in 3 of 3 tries"
    ]


def test_one_off_disagreement_that_does_not_repeat_passes_the_gate() -> None:
    run = _run("a:answer_relevance")
    agreed_again = _judgment("a", SignalKey.ANSWER_RELEVANCE, True, True)

    assert regressions(BASELINE, 0.9, run, {"a:answer_relevance": [agreed_again] * 2}) == []


def test_judge_below_the_threshold_fails_the_gate() -> None:
    run = _run("a:groundedness", "b:groundedness")
    agreed_again = _judgment("a", SignalKey.GROUNDEDNESS, True, True)
    rechecks = {name: [agreed_again] * 2 for name in ("a:groundedness", "b:groundedness")}

    found = regressions(BASELINE, 0.9, run, rechecks)

    assert found == ["groundedness agreement 0.800 is below 0.90"]


def test_judge_that_misses_bad_answers_fails_the_gate_even_with_high_agreement() -> None:
    judgments = [_judgment(str(number), SignalKey.GROUNDEDNESS, True, True) for number in range(27)]
    judgments += [
        _judgment(f"bad{number}", SignalKey.GROUNDEDNESS, False, True) for number in (1, 2)
    ]
    judgments += [_judgment("bad3", SignalKey.GROUNDEDNESS, False, False)]

    assert below_threshold(0.9, judgments) == ["groundedness caught 1 of 3 answers labeled fail"]


def test_judgment_that_could_not_run_fails_the_gate() -> None:
    found = regressions(BASELINE, 0.9, _run(errored=("c:groundedness",)), {})

    assert found[0] == "judgments could not run: ['c:groundedness']"


def test_committed_baseline_matches_the_case_file() -> None:
    committed = Baseline.model_validate_json(BASELINE_PATH.read_text(encoding="utf-8"))
    names = {
        f"{case.id}:{key}"
        for case in CASE_FILE.cases
        if case.split == "heldout"
        for key in case.expect
    }

    assert {*committed.always_agreed, *committed.sometimes_disagreed} == names
    assert committed.judgments == len(names)


def test_baseline_from_another_model_or_other_cases_must_be_rewritten() -> None:
    assert stale(BASELINE, "judge-b", _run()) == [
        "the baseline is for judge-a, this run used judge-b"
    ]
    assert stale(BASELINE, "judge-a", _run()[:-3]) == [
        "the held-out cases changed since the baseline"
    ]
    assert stale(BASELINE, "judge-a", _run()) == []


def test_baseline_written_for_an_older_prompt_must_be_rewritten() -> None:
    older = BASELINE.model_copy(update={"prompt_versions": {"groundedness": "older"}})

    assert stale(older, "judge-a", _run()) == ["a judge prompt changed since the baseline"]
