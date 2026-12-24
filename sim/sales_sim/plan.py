import enum
import random
from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

from sales_sim.scenarios import Catalogue, Declined, LeadCapture, Scenario, ScenarioKind

KIND_ORDER: tuple[ScenarioKind, ...] = (
    ScenarioKind.CONTENT_ERROR,
    ScenarioKind.KNOWLEDGE_GAP,
    ScenarioKind.ORDINARY,
    ScenarioKind.PRODUCT,
    ScenarioKind.CONTENT_ERROR,
    ScenarioKind.KNOWLEDGE_GAP,
    ScenarioKind.OUT_OF_STOCK,
    ScenarioKind.OUT_OF_SCOPE,
    ScenarioKind.BULK_PURCHASE,
    ScenarioKind.CONTENT_ERROR,
    ScenarioKind.KNOWLEDGE_GAP,
    ScenarioKind.ORDINARY,
)

THUMBS_DOWN_COMMENTS: tuple[str, ...] = (
    "這跟我之前看到的規定不一樣",
    "答案好像不對",
    "跟門市人員講的不一樣",
)


class ReactionRules(BaseModel):
    model_config = ConfigDict(frozen=True)

    thumbs_down_when_answer_differs_from_truth: float = Field(default=0.7, ge=0, le=1)
    rephrase_when_abstained: float = Field(default=0.4, ge=0, le=1)
    escalate_when_abstained: float = Field(default=0.3, ge=0, le=1)
    thumbs_up_when_answer_is_right: float = Field(default=0.2, ge=0, le=1)
    follow_up: float = Field(default=0.35, ge=0, le=1)


class RunLimits(BaseModel):
    model_config = ConfigDict(frozen=True)

    max_turns: int = Field(default=30, ge=1)
    max_conversations: int = Field(default=30, ge=1)
    time_limit_seconds: float = Field(default=900, gt=0)
    chat_requests_per_minute: int = Field(default=15, ge=1)


class AfterAbstention(enum.StrEnum):
    REPHRASE = "rephrase"
    ESCALATE = "escalate"
    LEAVE = "leave"


@dataclass(frozen=True)
class Dice:
    thumbs_down: bool
    thumbs_down_comment: str
    after_abstention: AfterAbstention
    thumbs_up: bool
    follow_up: bool


@dataclass(frozen=True)
class ConversationPlan:
    client_id: str
    scenario: Scenario
    dice: Dice

    @property
    def may_rephrase(self) -> bool:
        return self.dice.after_abstention is AfterAbstention.REPHRASE and not isinstance(
            self.scenario.expectation, Declined
        )

    @property
    def asks_follow_up(self) -> bool:
        return self.dice.follow_up and self.scenario.follow_up is not None

    @property
    def max_turns(self) -> int:
        return (
            1
            + int(self.may_rephrase)
            + int(self.asks_follow_up)
            + int(isinstance(self.scenario.expectation, LeadCapture))
        )


@dataclass(frozen=True)
class RunPlan:
    seed: int
    limits: RunLimits
    rules: ReactionRules
    conversations: tuple[ConversationPlan, ...]
    fixed_content_errors: tuple[str, ...]

    @property
    def max_turns(self) -> int:
        return sum(conversation.max_turns for conversation in self.conversations)


def roll(rng: random.Random, rules: ReactionRules) -> Dice:
    thumbs_down = rng.random() < rules.thumbs_down_when_answer_differs_from_truth
    comment = rng.choice(THUMBS_DOWN_COMMENTS)
    abstention = rng.random()
    if abstention < rules.rephrase_when_abstained:
        after_abstention = AfterAbstention.REPHRASE
    elif abstention < rules.rephrase_when_abstained + rules.escalate_when_abstained:
        after_abstention = AfterAbstention.ESCALATE
    else:
        after_abstention = AfterAbstention.LEAVE
    return Dice(
        thumbs_down=thumbs_down,
        thumbs_down_comment=comment,
        after_abstention=after_abstention,
        thumbs_up=rng.random() < rules.thumbs_up_when_answer_is_right,
        follow_up=rng.random() < rules.follow_up,
    )


def _in_kind_order(catalogue: Catalogue, rng: random.Random) -> list[Scenario]:
    pools = {kind: list(catalogue.of_kind(kind)) for kind in ScenarioKind}
    for pool in pools.values():
        rng.shuffle(pool)
    ordered: list[Scenario] = []
    while any(pools.values()):
        for kind in KIND_ORDER:
            if pools[kind]:
                ordered.append(pools[kind].pop())
    return ordered


def build_plan(
    catalogue: Catalogue,
    *,
    seed: int,
    limits: RunLimits,
    rules: ReactionRules,
    only: Sequence[str] = (),
) -> RunPlan:
    if rules.rephrase_when_abstained + rules.escalate_when_abstained > 1:
        raise ValueError("rephrase_when_abstained and escalate_when_abstained add up to over 1")
    rng = random.Random(seed)
    chosen = (
        [catalogue.by_id(scenario_id) for scenario_id in only]
        if only
        else _in_kind_order(catalogue, rng)
    )
    conversations: list[ConversationPlan] = []
    turns = 0
    for scenario in chosen:
        if len(conversations) == limits.max_conversations:
            break
        planned = ConversationPlan(
            client_id=f"sim-{seed}-{len(conversations) + 1:02d}",
            scenario=scenario,
            dice=roll(rng, rules),
        )
        if turns + planned.max_turns > limits.max_turns:
            continue
        conversations.append(planned)
        turns += planned.max_turns
    return RunPlan(seed, limits, rules, tuple(conversations), catalogue.fixed_content_errors)
