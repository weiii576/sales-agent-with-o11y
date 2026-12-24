import json
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sales_core.db.models import FailureType
from sales_core.fixes.reviews import (
    SIMULATED_REVIEW_MARKER,
    FeedbackRecord,
    Review,
    WrongAnswer,
    parse_reviews,
)
from sales_core.settings import Settings
from sales_sim.cli import Wiring, main
from sales_sim.customer import JsonModel
from sales_sim.reactions import Verdict
from sales_sim.review import NoReview, NotWrong, ReviewBoard, Wrong, decide
from sales_sim.scenarios import Scenario
from sales_sim.testing import (
    BULK,
    CASH_ON_DELIVERY,
    CATALOGUE,
    COD_TRUTH,
    CONTACT,
    EAR_TIPS,
    NO_ANSWER,
    RIGHT_SHIPPING,
    SHIPPING,
    SHIPPING_DOC,
    SHIPPING_TRUTH,
    WEATHER,
    WRONG_SHIPPING,
    FakeApi,
    FakeBoard,
    FakeClock,
    FakeJsonModel,
    truth_by_answer,
)

NOW = datetime(2026, 12, 24, 3, 0, tzinfo=UTC)
CERTAIN = ["--thumbs-down", "1", "--rephrase", "1", "--escalate", "0", "--thumbs-up", "0"]
REPHRASED_COD = f"我換個方式問，{CASH_ON_DELIVERY.question}"


def _customer(system_prompt: str, user_prompt: str) -> str:
    intent = user_prompt.splitlines()[-1].split("：", 1)[1]
    return json.dumps({"message": f"欸想問一下 {intent}"}, ensure_ascii=False)


@dataclass
class Bench:
    output_dir: Path
    api: FakeApi = field(default_factory=FakeApi)
    clock: FakeClock = field(default_factory=FakeClock)
    board: FakeBoard | None = field(default_factory=FakeBoard)
    models: dict[str, FakeJsonModel] = field(default_factory=dict)
    key: str | None = "test-key"
    review_boards_opened: int = 0

    def _model(self, name: str, temperature: float) -> JsonModel:
        reply: Callable[[str, str], str] = truth_by_answer if temperature == 0 else _customer
        self.models[name] = FakeJsonModel(name, reply)
        return self.models[name]

    def _board(self, settings: Settings) -> ReviewBoard | None:
        self.review_boards_opened += 1
        return self.board

    def run(self, *arguments: str, only: Sequence[Scenario] = ()) -> int:
        wiring = Wiring(
            settings=lambda: Settings(
                _env_file=None,
                deepinfra_api_key=self.key,
                langsmith_api_key=None,
            ),
            catalogue=lambda: CATALOGUE,
            api_transport=self.api.transport(),
            models=lambda settings: self._model if settings.deepinfra_api_key else None,
            review_board=self._board,
            clock=self.clock,
            sleep=self.clock.sleep,
            now=lambda: NOW,
        )
        chosen = ["--only", ",".join(scenario.id for scenario in only)] if only else []
        return main(
            ["--output-dir", str(self.output_dir), "--verbatim", *chosen, *arguments], wiring
        )

    def report(self) -> dict[str, object]:
        (written,) = self.output_dir.glob("*.json")
        loaded: dict[str, object] = json.loads(written.read_text(encoding="utf-8"))
        return loaded

    def reviews(self) -> list[Review]:
        assert self.board is not None
        batch = parse_reviews(
            FeedbackRecord(
                run_id=row.run_id,
                key=row.key,
                score=row.score,
                value=row.value,
                modified_at=NOW + timedelta(seconds=index),
                comment=row.comment,
            )
            for index, row in enumerate(self.board.rows)
        )
        assert batch.incomplete == ()
        return list(batch.reviews)


@pytest.fixture
def bench(tmp_path: Path) -> Bench:
    return Bench(tmp_path / "output")


def test_dry_run_prints_the_trace_count_and_sends_nothing(
    bench: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    assert bench.run("--dry-run", "--turns", "6", "--simulate-review") == 0

    printed = capsys.readouterr().out
    assert "creates at most" in printed
    assert "no request was sent" in printed
    assert bench.api.requests == 0
    assert bench.models == {}
    assert bench.review_boards_opened == 0
    assert not bench.output_dir.exists()


def test_plan_is_printed_before_the_first_request(
    bench: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    bench.api.on_chat = lambda: print("first request")

    bench.run(only=[SHIPPING])

    printed = capsys.readouterr().out
    assert printed.index("creates at most") < printed.index("first request")


def test_wrong_answer_from_a_planted_error_gets_a_thumbs_down_with_a_comment(
    bench: Bench,
) -> None:
    bench.api.replies[SHIPPING.question] = WRONG_SHIPPING

    assert bench.run(*CERTAIN, only=[SHIPPING]) == 0

    (given,) = bench.api.feedback
    assert given["run_id"] == str(bench.api.run_id_of(SHIPPING.question))
    assert given["score"] == 0
    assert isinstance(given["comment"], str) and given["comment"]
    totals = bench.report()["totals"]
    assert totals["expected_failure_types"] == {"B": {"scenarios": 1, "showed_up": 1}}
    assert totals["reactions"] == {"thumbs_down": 1}
    assert totals["runs_the_customer_saw_flagged"] == 1


def test_planted_error_that_was_fixed_gets_no_thumbs_down(bench: Bench) -> None:
    bench.api.replies[SHIPPING.question] = RIGHT_SHIPPING

    bench.run(*CERTAIN, only=[SHIPPING])

    assert bench.api.feedback == []
    totals = bench.report()["totals"]
    assert totals["expected_failure_types"] == {"B": {"scenarios": 1, "showed_up": 0}}


def test_right_answer_gets_a_thumbs_up_only_when_the_dice_say_so(bench: Bench) -> None:
    bench.api.replies[SHIPPING.question] = RIGHT_SHIPPING

    bench.run("--thumbs-up", "1", only=[SHIPPING])

    assert [given["score"] for given in bench.api.feedback] == [1]


def test_customer_rephrases_in_the_same_thread_then_escalates(bench: Bench) -> None:
    bench.api.default = NO_ANSWER

    bench.run(*CERTAIN, only=[CASH_ON_DELIVERY])

    first, second = bench.api.chats
    assert first["message"] == CASH_ON_DELIVERY.question
    assert second["message"] == REPHRASED_COD
    assert "thread_id" not in first
    assert uuid.UUID(second["thread_id"])
    assert first["client_id"] == second["client_id"] == "sim-1-01"
    assert bench.api.escalations == [bench.api.run_id_of(REPHRASED_COD)]
    assert bench.report()["totals"]["expected_failure_types"] == {
        "A": {"scenarios": 1, "showed_up": 1}
    }


def test_customer_escalates_right_away_when_the_dice_say_so(bench: Bench) -> None:
    bench.api.default = NO_ANSWER

    bench.run("--rephrase", "0", "--escalate", "1", only=[CASH_ON_DELIVERY])

    assert len(bench.api.chats) == 1
    assert bench.api.escalations == [bench.api.run_id_of(CASH_ON_DELIVERY.question)]


def test_follow_up_turn_continues_the_thread_and_draws_no_reaction(bench: Bench) -> None:
    bench.run("--follow-up", "1", "--thumbs-up", "0", only=[EAR_TIPS])

    _first, second = bench.api.chats
    assert second["message"] == "那充電盒呢？"
    assert second["thread_id"]
    assert bench.api.feedback == []
    assert bench.report()["totals"]["follow_up_turns"] == 1


def test_bulk_buyer_leaves_fake_contact_details_which_the_report_masks(bench: Bench) -> None:
    bench.run(only=[BULK])

    assert [chat["message"] for chat in bench.api.chats] == [BULK.question, CONTACT]
    assert "0900-000-000" not in json.dumps(bench.report(), ensure_ascii=False)


def test_each_customer_has_its_own_client_id_and_thread(bench: Bench) -> None:
    bench.run(only=[SHIPPING, EAR_TIPS, WEATHER])

    assert [chat["client_id"] for chat in bench.api.chats] == ["sim-1-01", "sim-1-02", "sim-1-03"]
    assert all("thread_id" not in chat for chat in bench.api.chats)


def test_run_never_sends_more_turns_than_the_plan_announced(bench: Bench) -> None:
    bench.api.default = NO_ANSWER

    bench.run(*CERTAIN, "--follow-up", "1", "--turns", "5", "--seed", "3")

    report = bench.report()
    assert 0 < len(bench.api.chats) <= report["planned_max_turns"] <= 5
    assert report["totals"]["traces"] == len(bench.api.chats)


def test_time_limit_stops_the_run_between_turns_and_still_writes_the_report(
    bench: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    bench.api.on_chat = lambda: bench.clock.sleep(40)

    code = bench.run("--time-limit", "100", only=[SHIPPING, EAR_TIPS, WEATHER, BULK])

    assert code == 1
    assert len(bench.api.chats) == 3
    assert "time limit of 100 seconds" in str(bench.report()["stopped_early"])
    assert "stopped early" in capsys.readouterr().out


def test_api_outage_stops_the_run_and_reports_it(bench: Bench) -> None:
    bench.api.rate_limits = ["1"] * 10

    assert bench.run(only=[SHIPPING, EAR_TIPS]) == 1
    assert "429" in str(bench.report()["stopped_early"])
    assert bench.report()["totals"]["rate_limited_responses"] == 4


def test_customer_model_writes_the_messages_and_never_sees_a_truth(bench: Bench) -> None:
    bench.api.default = NO_ANSWER
    wiring_arguments = ["--customer-model", "google/fake-customer", "--truth-model", "judge/fake"]
    bench.api.replies[f"欸想問一下 {SHIPPING.question}"] = WRONG_SHIPPING

    code = main(
        [
            "--output-dir",
            str(bench.output_dir),
            *CERTAIN,
            "--follow-up",
            "1",
            "--only",
            "B07,A03",
            *wiring_arguments,
        ],
        Wiring(
            settings=lambda: Settings(_env_file=None, deepinfra_api_key="k"),
            catalogue=lambda: CATALOGUE,
            api_transport=bench.api.transport(),
            models=lambda settings: bench._model,
            clock=bench.clock,
            sleep=bench.clock.sleep,
            now=lambda: NOW,
        ),
    )

    assert code == 0
    assert bench.api.chats[0]["message"] == f"欸想問一下 {SHIPPING.question}"
    customer = bench.models["google/fake-customer"]
    assert len(customer.prompts) == 4
    seen = "\n".join(system + user for system, user in customer.prompts)
    assert SHIPPING_TRUTH not in seen and COD_TRUTH not in seen
    assert "1,500" not in seen and "10,000" not in seen
    assert bench.api.feedback[0]["score"] == 0
    report = bench.report()
    assert report["customer_model"]["calls"] == 4
    assert report["truth_check_model"]["model"] == "judge/fake"


def test_customer_model_from_the_agents_own_family_is_refused(
    bench: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(
        [
            "--customer-model",
            "deepseek-ai/DeepSeek-V4-Flash",
            "--output-dir",
            str(bench.output_dir),
        ],
        Wiring(
            settings=lambda: Settings(_env_file=None, deepinfra_api_key="k"),
            catalogue=lambda: CATALOGUE,
            api_transport=bench.api.transport(),
            models=lambda settings: bench._model,
        ),
    )

    assert code == 2
    assert "same family" in capsys.readouterr().out
    assert bench.api.requests == 0


def test_run_without_a_model_key_says_how_to_run_without_models(
    bench: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    bench.key = None

    assert bench.run(only=[SHIPPING]) == 2
    assert "--verbatim --no-truth-check" in capsys.readouterr().out
    assert bench.api.requests == 0


def test_run_without_any_model_still_talks_and_reacts_to_abstention(bench: Bench) -> None:
    bench.key = None
    bench.api.default = NO_ANSWER
    bench.api.replies[SHIPPING.question] = WRONG_SHIPPING

    code = bench.run(
        "--no-truth-check", "--rephrase", "0", "--escalate", "1", only=[SHIPPING, CASH_ON_DELIVERY]
    )

    assert code == 0
    assert bench.api.feedback == []
    assert len(bench.api.escalations) == 1
    assert bench.report()["totals"]["verdicts"] == {"unchecked": 1, "abstained": 1}


def test_nothing_is_reviewed_without_the_flag(bench: Bench) -> None:
    assert bench.board is not None
    bench.board.flag_everything = True
    bench.api.replies[SHIPPING.question] = WRONG_SHIPPING

    bench.run(*CERTAIN, only=[SHIPPING])

    assert bench.review_boards_opened == 0
    assert bench.board.rows == []
    assert bench.report()["review"] is None


def test_simulated_review_of_a_content_error_reads_back_as_type_b_with_the_marker(
    bench: Bench,
) -> None:
    assert bench.board is not None
    bench.board.flag_everything = True
    bench.api.replies[SHIPPING.question] = WRONG_SHIPPING

    bench.run(*CERTAIN, "--simulate-review", only=[SHIPPING])

    run_id = bench.api.run_id_of(SHIPPING.question)
    (review,) = bench.reviews()
    assert review.run_id == run_id
    assert review.simulated is True
    assert review.finding == WrongAnswer(FailureType.CONTENT_ERROR, SHIPPING_TRUTH, SHIPPING_DOC)
    assert {row.key for row in bench.board.rows} == {
        "is_wrong",
        "failure_type",
        "correction",
        "expected_doc",
    }
    for row in bench.board.rows:
        assert row.comment.startswith(SIMULATED_REVIEW_MARKER)
        assert "不是人工審核" in row.comment
        assert "sim-20261224T030000Z-s1" in row.comment
        assert SHIPPING.question not in row.comment


def test_simulated_review_of_a_gap_reads_back_as_type_a_without_a_document(bench: Bench) -> None:
    assert bench.board is not None
    bench.board.flag_everything = True
    bench.api.default = NO_ANSWER

    bench.run("--rephrase", "0", "--escalate", "0", "--simulate-review", only=[CASH_ON_DELIVERY])

    (review,) = bench.reviews()
    assert review.simulated is True
    assert review.finding == WrongAnswer(FailureType.KNOWLEDGE_GAP, COD_TRUTH, None)


def test_gap_asked_twice_in_one_conversation_becomes_one_review_not_two(bench: Bench) -> None:
    assert bench.board is not None
    bench.board.flag_everything = True
    bench.api.default = NO_ANSWER

    bench.run(*CERTAIN, "--simulate-review", only=[CASH_ON_DELIVERY])

    assert len(bench.api.chats) == 2
    (review,) = bench.reviews()
    assert review.run_id == bench.api.run_id_of(CASH_ON_DELIVERY.question)
    (left,) = bench.report()["review"]["skipped"]
    assert left["run_id"] == str(bench.api.run_id_of(REPHRASED_COD))
    assert "already carries the review" in left["reason"]


def test_flagged_run_whose_answer_was_right_is_reviewed_as_not_wrong(bench: Bench) -> None:
    assert bench.board is not None
    bench.board.flag_everything = True
    bench.api.replies[SHIPPING.question] = RIGHT_SHIPPING

    bench.run("--simulate-review", only=[SHIPPING])

    (review,) = bench.reviews()
    assert review.finding is None and review.simulated is True
    assert [(row.key, row.score, row.value) for row in bench.board.rows] == [("is_wrong", 0, "否")]


def test_simulated_review_touches_only_flagged_runs_of_this_simulator_run(bench: Bench) -> None:
    assert bench.board is not None
    someone_elses = uuid.uuid4()
    bench.api.default = NO_ANSWER
    bench.api.replies[SHIPPING.question] = WRONG_SHIPPING

    def flag_the_gap_only() -> None:
        if len(bench.api.run_ids) == 1:
            assert bench.board is not None
            bench.board.flags = {someone_elses, bench.api.run_ids[0]}

    bench.api.on_chat = flag_the_gap_only
    bench.run(
        "--rephrase", "0", "--escalate", "0", "--simulate-review", only=[CASH_ON_DELIVERY, SHIPPING]
    )

    assert set(bench.board.asked_about) == set(bench.api.run_ids)
    assert {row.run_id for row in bench.board.rows} == {
        bench.api.run_id_of(CASH_ON_DELIVERY.question)
    }
    assert someone_elses not in bench.board.asked_about


def test_simulated_review_never_reviews_a_scenario_without_a_known_truth(
    bench: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    assert bench.board is not None
    bench.board.flag_everything = True
    bench.api.default = NO_ANSWER

    bench.run("--follow-up", "1", "--simulate-review", only=[EAR_TIPS, WEATHER, BULK])

    assert bench.board.rows == []
    review = bench.report()["review"]
    assert len(review["skipped"]) == len(bench.api.chats) >= 5
    assert "left for a person" in capsys.readouterr().out


def test_simulated_review_waits_for_the_judges_before_it_reads_the_flags(bench: Bench) -> None:
    bench.run("--simulate-review", "--review-wait", "33", only=[EAR_TIPS])

    assert bench.clock.slept[-1] == 33


def test_simulated_review_without_langsmith_says_there_is_nothing_to_write_to(
    bench: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    bench.board = None
    bench.api.replies[SHIPPING.question] = WRONG_SHIPPING

    assert bench.run(*CERTAIN, "--simulate-review", only=[SHIPPING]) == 0

    assert "nothing to write to" in capsys.readouterr().out
    assert bench.report()["review"] == {
        "available": False,
        "runs_created": 0,
        "runs_flagged": 0,
        "written": [],
        "skipped": [],
    }
    assert len(bench.api.feedback) == 1


@pytest.mark.parametrize(
    ("scenario", "verdict", "cited", "decision"),
    [
        (SHIPPING, Verdict.DIFFERS_FROM_TRUTH, (), NoReview),
        (SHIPPING, Verdict.DIFFERS_FROM_TRUTH, ("kb/policies/returns.md",), NoReview),
        (SHIPPING, Verdict.ABSTAINED, (SHIPPING_DOC,), NoReview),
        (SHIPPING, Verdict.UNCHECKED, (SHIPPING_DOC,), NoReview),
        (SHIPPING, Verdict.FAILED, (), NoReview),
        (SHIPPING, Verdict.MATCHES_TRUTH, (), NotWrong),
        (CASH_ON_DELIVERY, Verdict.MATCHES_TRUTH, (), NotWrong),
        (CASH_ON_DELIVERY, Verdict.DIFFERS_FROM_TRUTH, (), Wrong),
        (CASH_ON_DELIVERY, Verdict.UNCHECKED, (), NoReview),
        (EAR_TIPS, Verdict.ABSTAINED, (), NoReview),
        (WEATHER, Verdict.ANSWERED, (), NoReview),
        (BULK, Verdict.ABSTAINED, (), NoReview),
    ],
)
def test_review_marks_wrong_only_what_the_scenario_substantiates(
    scenario: Scenario, verdict: Verdict, cited: tuple[str, ...], decision: type
) -> None:
    assert isinstance(decide(scenario.expectation, verdict, cited), decision)


def test_unusable_model_replies_fall_back_without_inventing_a_verdict(bench: Bench) -> None:
    bench.api.replies[SHIPPING.question] = WRONG_SHIPPING

    def garbage(name: str, temperature: float) -> JsonModel:
        bench.models[name] = FakeJsonModel(name, lambda system, user: "not json")
        return bench.models[name]

    code = main(
        ["--output-dir", str(bench.output_dir), *CERTAIN, "--only", "B07"],
        Wiring(
            settings=lambda: Settings(_env_file=None, deepinfra_api_key="k"),
            catalogue=lambda: CATALOGUE,
            api_transport=bench.api.transport(),
            models=lambda settings: garbage,
            clock=bench.clock,
            sleep=bench.clock.sleep,
            now=lambda: NOW,
        ),
    )

    assert code == 0
    assert bench.api.chats[0]["message"] == SHIPPING.question
    assert bench.api.feedback == []
    report = bench.report()
    assert report["totals"]["verdicts"] == {"unchecked": 1}
    assert report["customer_model"]["unusable_replies"] == 1
    assert report["truth_check_model"]["unusable_replies"] == 1
