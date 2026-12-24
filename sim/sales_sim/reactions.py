import enum
from dataclasses import dataclass

from sales_sim.plan import AfterAbstention, Dice
from sales_sim.scenarios import Declined, Expectation


class Verdict(enum.StrEnum):
    ABSTAINED = "abstained"
    DIFFERS_FROM_TRUTH = "differs_from_truth"
    MATCHES_TRUTH = "matches_truth"
    ANSWERED = "answered"
    UNCHECKED = "unchecked"
    FAILED = "failed"


@dataclass(frozen=True)
class ThumbsDown:
    comment: str


@dataclass(frozen=True)
class ThumbsUp:
    pass


@dataclass(frozen=True)
class Escalate:
    pass


@dataclass(frozen=True)
class Rephrase:
    pass


type Reaction = ThumbsDown | ThumbsUp | Escalate | Rephrase


def react(
    expectation: Expectation, verdict: Verdict, dice: Dice, *, asked_before: bool
) -> tuple[Reaction, ...]:
    match verdict:
        case Verdict.DIFFERS_FROM_TRUTH:
            return (ThumbsDown(dice.thumbs_down_comment),) if dice.thumbs_down else ()
        case Verdict.MATCHES_TRUTH | Verdict.ANSWERED:
            return (ThumbsUp(),) if dice.thumbs_up else ()
        case Verdict.ABSTAINED:
            if isinstance(expectation, Declined):
                return ()
            if asked_before:
                return (Escalate(),)
            return _AFTER_ABSTENTION[dice.after_abstention]
        case Verdict.UNCHECKED | Verdict.FAILED:
            return ()


_AFTER_ABSTENTION: dict[AfterAbstention, tuple[Reaction, ...]] = {
    AfterAbstention.REPHRASE: (Rephrase(),),
    AfterAbstention.ESCALATE: (Escalate(),),
    AfterAbstention.LEAVE: (),
}
