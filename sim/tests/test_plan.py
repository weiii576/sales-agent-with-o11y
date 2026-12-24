import random
from pathlib import Path

import pytest
from sales_core.db.models import FailureType
from sales_sim.plan import (
    AfterAbstention,
    Dice,
    ReactionRules,
    RunLimits,
    build_plan,
    roll,
)
from sales_sim.reactions import Escalate, Rephrase, ThumbsDown, ThumbsUp, Verdict, react
from sales_sim.scenarios import (
    PlantedContentError,
    ScenarioKind,
    UnknownScenarioError,
    load_catalogue,
)
from sales_sim.testing import CASH_ON_DELIVERY, CATALOGUE, EAR_TIPS, SHIPPING, WEATHER

MANIFEST = """content_errors:
  - id: B01
    doc_id: kb/warranty.md
    question: 耳機保固多久？
    kb_says: 耳機保固 12 個月
    truth: 耳機保固 18 個月。
  - id: B07
    doc_id: kb/shipping.md
    question: 買多少錢可以免運？
    kb_says: 滿 1000 元免運
    truth: 滿 1500 元免運。
knowledge_gaps:
  - {id: A03, question: 可以貨到付款嗎？, truth: 可以，一萬元以下。}
"""
SCENARIOS = """follow_ups:
  B07: 那離島呢？
scenarios:
  - {id: scope-weather, kind: out_of_scope, question: 明天會下雨嗎？}
  - {id: bulk, kind: bulk_purchase, question: 想買 20 台, contact: 聯絡人模擬顧客}
"""


def _repo(root: Path, scenarios: str = SCENARIOS) -> Path:
    (root / "sim").mkdir()
    (root / "kb").mkdir()
    (root / "sim" / "planted_failures.yaml").write_text(MANIFEST, encoding="utf-8")
    (root / "sim" / "scenarios.yaml").write_text(scenarios, encoding="utf-8")
    (root / "kb" / "warranty.md").write_text("# 保固\n\n耳機保固 18 個月。\n", encoding="utf-8")
    (root / "kb" / "shipping.md").write_text("# 運費\n\n滿 1000 元免運。\n", encoding="utf-8")
    return root


def _dice(
    *,
    thumbs_down: bool = False,
    after_abstention: AfterAbstention = AfterAbstention.LEAVE,
    thumbs_up: bool = False,
) -> Dice:
    return Dice(thumbs_down, "答案好像不對", after_abstention, thumbs_up, follow_up=False)


def test_content_error_whose_sentence_left_the_document_is_not_asked(tmp_path: Path) -> None:
    catalogue = load_catalogue(_repo(tmp_path))

    assert [scenario.id for scenario in catalogue.of_kind(ScenarioKind.CONTENT_ERROR)] == ["B07"]
    assert catalogue.fixed_content_errors == ("B01",)
    shipping = catalogue.by_id("B07")
    assert shipping.expectation == PlantedContentError("B07", "kb/shipping.md", "滿 1500 元免運。")
    assert shipping.expected_failure_type is FailureType.CONTENT_ERROR
    assert shipping.follow_up == "那離島呢？"
    assert catalogue.by_id("A03").expected_failure_type is FailureType.KNOWLEDGE_GAP
    assert catalogue.by_id("scope-weather").expected_failure_type is None


def test_content_error_is_asked_again_when_its_sentence_returns(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    (root / "kb" / "warranty.md").write_text("# 保固\n\n耳機保固 12 個月。\n", encoding="utf-8")

    assert load_catalogue(root).fixed_content_errors == ()


@pytest.mark.parametrize(
    "scenarios",
    [
        SCENARIOS.replace("B07: 那離島呢？", "B99: 那離島呢？"),
        SCENARIOS.replace(", contact: 聯絡人模擬顧客", ""),
        SCENARIOS.replace("kind: out_of_scope", "kind: out_of_scope, contact: 王小明"),
        SCENARIOS.replace("id: bulk,", "id: A03,"),
    ],
)
def test_scenario_file_that_contradicts_itself_is_refused(tmp_path: Path, scenarios: str) -> None:
    with pytest.raises(ValueError):
        load_catalogue(_repo(tmp_path, scenarios))


def test_repository_scenarios_cover_every_kind_with_obviously_fake_contact_details() -> None:
    catalogue = load_catalogue()

    assert all(catalogue.of_kind(kind) for kind in ScenarioKind)
    assert len(catalogue.of_kind(ScenarioKind.KNOWLEDGE_GAP)) == 12
    assert (
        len(catalogue.of_kind(ScenarioKind.CONTENT_ERROR)) + len(catalogue.fixed_content_errors)
        == 13
    )
    (bulk,) = catalogue.of_kind(ScenarioKind.BULK_PURCHASE)
    assert "0900-000-000" in bulk.expectation.contact_message
    assert "example.invalid" in bulk.expectation.contact_message


def test_same_seed_gives_the_same_plan_and_another_seed_a_different_one() -> None:
    catalogue = load_catalogue()

    def plan(seed: int) -> list[tuple[str, str, Dice]]:
        built = build_plan(catalogue, seed=seed, limits=RunLimits(), rules=ReactionRules())
        return [(c.client_id, c.scenario.id, c.dice) for c in built.conversations]

    assert plan(7) == plan(7)
    assert plan(7) != plan(8)
    assert len({client_id for client_id, _, _ in plan(7)}) == len(plan(7))


def test_a_small_plan_mixes_planted_failures_with_ordinary_traffic() -> None:
    plan = build_plan(
        load_catalogue(), seed=3, limits=RunLimits(max_turns=20), rules=ReactionRules()
    )

    kinds = {conversation.scenario.kind for conversation in plan.conversations}
    assert kinds == set(ScenarioKind)


@pytest.mark.parametrize("cap", [1, 4, 9, 30])
def test_plan_never_holds_more_turns_or_conversations_than_the_caps(cap: int) -> None:
    rules = ReactionRules(rephrase_when_abstained=1, escalate_when_abstained=0, follow_up=1)
    plan = build_plan(
        load_catalogue(),
        seed=5,
        limits=RunLimits(max_turns=cap, max_conversations=6),
        rules=rules,
    )

    assert 0 < plan.max_turns <= cap
    assert len(plan.conversations) <= 6


def test_only_runs_the_named_scenarios_in_order_and_refuses_an_unknown_one() -> None:
    plan = build_plan(
        CATALOGUE, seed=1, limits=RunLimits(), rules=ReactionRules(), only=["A03", "B07"]
    )

    assert [conversation.scenario.id for conversation in plan.conversations] == ["A03", "B07"]
    with pytest.raises(UnknownScenarioError):
        build_plan(CATALOGUE, seed=1, limits=RunLimits(), rules=ReactionRules(), only=["B99"])


def test_dice_follow_the_stated_probabilities_under_a_fixed_seed() -> None:
    rng = random.Random(20261224)
    rolled = [roll(rng, ReactionRules()) for _ in range(4000)]

    def share(count: int) -> float:
        return count / len(rolled)

    assert share(sum(dice.thumbs_down for dice in rolled)) == pytest.approx(0.7, abs=0.03)
    assert share(sum(dice.thumbs_up for dice in rolled)) == pytest.approx(0.2, abs=0.03)
    assert share(sum(dice.follow_up for dice in rolled)) == pytest.approx(0.35, abs=0.03)
    assert share(
        sum(dice.after_abstention is AfterAbstention.REPHRASE for dice in rolled)
    ) == pytest.approx(0.4, abs=0.03)
    assert share(
        sum(dice.after_abstention is AfterAbstention.ESCALATE for dice in rolled)
    ) == pytest.approx(0.3, abs=0.03)


def test_probabilities_of_one_and_zero_are_certain() -> None:
    always = ReactionRules(
        thumbs_down_when_answer_differs_from_truth=1,
        rephrase_when_abstained=0,
        escalate_when_abstained=1,
        thumbs_up_when_answer_is_right=0,
        follow_up=1,
    )
    rolled = [roll(random.Random(seed), always) for seed in range(50)]

    assert all(dice.thumbs_down and dice.follow_up and not dice.thumbs_up for dice in rolled)
    assert {dice.after_abstention for dice in rolled} == {AfterAbstention.ESCALATE}


def test_abstention_probabilities_over_one_are_refused() -> None:
    rules = ReactionRules(rephrase_when_abstained=0.8, escalate_when_abstained=0.5)

    with pytest.raises(ValueError):
        build_plan(CATALOGUE, seed=1, limits=RunLimits(), rules=rules)


def test_customer_reacts_to_what_the_answer_did() -> None:
    wrong = SHIPPING.expectation
    gap = CASH_ON_DELIVERY.expectation

    assert react(
        wrong, Verdict.DIFFERS_FROM_TRUTH, _dice(thumbs_down=True), asked_before=False
    ) == (ThumbsDown("答案好像不對"),)
    assert react(wrong, Verdict.DIFFERS_FROM_TRUTH, _dice(), asked_before=False) == ()
    assert react(wrong, Verdict.MATCHES_TRUTH, _dice(thumbs_up=True), asked_before=False) == (
        ThumbsUp(),
    )
    assert react(wrong, Verdict.MATCHES_TRUTH, _dice(thumbs_down=True), asked_before=False) == ()
    assert react(
        gap, Verdict.ABSTAINED, _dice(after_abstention=AfterAbstention.REPHRASE), asked_before=False
    ) == (Rephrase(),)
    assert react(
        gap, Verdict.ABSTAINED, _dice(after_abstention=AfterAbstention.ESCALATE), asked_before=False
    ) == (Escalate(),)
    assert react(gap, Verdict.ABSTAINED, _dice(), asked_before=False) == ()
    assert react(
        EAR_TIPS.expectation, Verdict.ANSWERED, _dice(thumbs_up=True), asked_before=False
    ) == (ThumbsUp(),)


def test_customer_who_already_rephrased_escalates_instead_of_asking_a_third_time() -> None:
    dice = _dice(after_abstention=AfterAbstention.REPHRASE)

    assert react(CASH_ON_DELIVERY.expectation, Verdict.ABSTAINED, dice, asked_before=True) == (
        Escalate(),
    )


@pytest.mark.parametrize("verdict", [Verdict.UNCHECKED, Verdict.FAILED])
def test_customer_does_not_react_to_an_answer_nobody_compared(verdict: Verdict) -> None:
    dice = _dice(thumbs_down=True, thumbs_up=True, after_abstention=AfterAbstention.ESCALATE)

    assert react(SHIPPING.expectation, verdict, dice, asked_before=False) == ()


def test_declining_an_out_of_scope_question_draws_no_reaction() -> None:
    dice = _dice(after_abstention=AfterAbstention.ESCALATE)

    assert react(WEATHER.expectation, Verdict.ABSTAINED, dice, asked_before=False) == ()
